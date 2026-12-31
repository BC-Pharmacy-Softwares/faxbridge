"""
WinRx Outgoing Fax Monitor.

WinRx saves a pair of files to the outgoing fax folder:
  <name>.xml  — job metadata (FAXNUM, NAME, SUBJECT, NOTE, COVERSHEET)
  <name>.pdf  — the document to fax (optional; may be absent for cover-only jobs)

FaxBridge watches that folder, parses each XML, sends the fax, then moves
both files to a Sent/ or Failed/ subfolder.

Windows Fax (modem) and RingCentral jobs finish asynchronously: after
submitting, the files wait in InProgress/ beside a <stem>.job note holding the
job ID, and are filed into Sent/ or Failed/ once the final result is reported.
"""
import json
import logging
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from db.winrx import IN_PROGRESS
from outbound import ringcentral

logger = logging.getLogger(__name__)

# Saving settings starts a new monitor while the old one may still be sending
_send_lock = threading.Lock()

DOC_EXTENSIONS = {".pdf", ".tif", ".tiff", ".PDF", ".TIF", ".TIFF"}


@dataclass
class FaxJob:
    fax_num: str
    name: str
    company: str
    subject: str
    note: str
    coversheet: bool
    xml_path: Path
    doc_path: Optional[Path]


def _find_companion(xml_path: Path, xml_filename_hint: str = "") -> Optional[Path]:
    """Find the document (PDF/TIF) that accompanies an XML fax job.

    Resolution order:
    1. Explicit filename from the XML <FILENAME> tag (absolute or relative to xml folder)
    2. Same stem as the XML with a document extension
    3. Any document file in the same folder whose stem shares the most characters
       with the XML stem (handles WinRx naming mismatches like 1126.pdf + 1126faxfile.xml)
    4. If exactly one document file is in the folder, use it (unambiguous)
    """
    folder = xml_path.parent
    stem = xml_path.stem

    # 1. Explicit hint from XML
    if xml_filename_hint:
        candidate = Path(xml_filename_hint)
        if not candidate.is_absolute():
            candidate = folder / candidate
        if candidate.exists() and candidate.suffix.lower().lstrip(".") in {"pdf", "tif", "tiff"}:
            logger.debug("companion from XML FILENAME tag: %s", candidate)
            return candidate

    # 2. Same-stem lookup
    for ext in DOC_EXTENSIONS:
        p = xml_path.with_suffix(ext)
        if p.exists():
            logger.debug("companion same-stem: %s", p)
            return p

    # 3+4. Scan folder
    docs = [p for p in folder.iterdir()
            if p.suffix in DOC_EXTENSIONS and p != xml_path]
    if not docs:
        logger.warning("No companion document found for %s", xml_path.name)
        return None
    if len(docs) == 1:
        logger.info("companion (only file in folder): %s", docs[0].name)
        return docs[0]

    # Pick the doc whose stem shares the longest common prefix with the xml stem
    def _score(p: Path) -> int:
        s = p.stem
        return sum(1 for a, b in zip(stem, s) if a == b)

    best = max(docs, key=_score)
    logger.info("companion (best stem match): %s", best.name)
    return best


def parse_job(xml_path: Path) -> FaxJob:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    # WinRx may include a FILENAME or ATTACHMENT tag pointing to the document
    filename_hint = (
        root.findtext("FILENAME") or
        root.findtext("ATTACHMENT") or
        root.findtext("DOCUMENT") or ""
    ).strip()
    doc = _find_companion(xml_path, filename_hint)
    if doc:
        logger.info("parse_job %s → doc: %s", xml_path.name, doc.name)
    else:
        logger.warning("parse_job %s → no companion document found", xml_path.name)
    return FaxJob(
        fax_num=(root.findtext("FAXNUM") or "").strip(),
        name=(root.findtext("NAME") or "").strip(),
        company=(root.findtext("COMPANY") or "").strip(),
        subject=(root.findtext("SUBJECT") or "").strip(),
        note=(root.findtext("NOTE") or "").strip(),
        coversheet=(root.findtext("COVERSHEET") or "N").strip().upper() == "Y",
        xml_path=xml_path,
        doc_path=doc,
    )


def _job_label(job_id: str) -> str:
    if job_id.startswith(ringcentral.JOB_PREFIX):
        return f"RingCentral fax {job_id[len(ringcentral.JOB_PREFIX):]}"
    return f"Windows job {job_id}"


def send_id_from_filename(name: str) -> str:
    """WinRx names jobs after their Send ID, e.g. '1136faxfile.xml' → '1136'."""
    m = re.match(r"\s*(\d+)", name)
    return m.group(1) if m else ""


def _move(path: Path, subfolder: Path) -> Path:
    """Move path into subfolder; return the new path (or the old one if the move failed)."""
    subfolder.mkdir(parents=True, exist_ok=True)
    dest = subfolder / path.name
    try:
        path.replace(dest)
        return dest
    except Exception as e:
        logger.warning("Could not move %s → %s: %s", path, dest, e)
        return path


def _move_job(job: FaxJob, subfolder: Path) -> None:
    job.xml_path = _move(job.xml_path, subfolder)
    if job.doc_path and job.doc_path.exists():
        job.doc_path = _move(job.doc_path, subfolder)


class WinRxMonitor:
    """
    Polls the WinRx outgoing fax folder every `interval` seconds.
    For each .xml job found, sends the fax and moves files to Sent/ or Failed/.
    """

    def __init__(
        self,
        folder: str,
        config,
        on_sent: Optional[Callable[[FaxJob], None]] = None,
        on_failed: Optional[Callable[[FaxJob, str], None]] = None,
        confirm_cb: Optional[Callable] = None,
        interval: int = 20,
        on_progress: Optional[Callable[[FaxJob, str, str], None]] = None,
        on_log_changed: Optional[Callable[[], None]] = None,
    ):
        self.folder = Path(folder)
        self.config = config
        self.on_sent = on_sent
        self.on_failed = on_failed
        self.on_progress = on_progress
        self.on_log_changed = on_log_changed
        self._log_changed = False
        self.confirm_cb = confirm_cb
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # xml stem → (FaxJob, windows job id, tiff path, last reported state)
        self._pending: dict[str, list] = {}
        self._folder_status: dict[str, tuple[Path, int, str]] = {}
        self._synced_status: dict[str, tuple[Path, int, str]] = {}

    @property
    def in_progress_dir(self) -> Path:
        return self.folder / "InProgress"

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="winrx-monitor")
        self._thread.start()
        logger.info("WinRx monitor started → %s", self.folder)

    def stop(self) -> None:
        self._stop_event.set()
        logger.info("WinRx monitor stopped")

    # ── Internal ─────────────────────────────────────────────────────────────

    def retry_failed(self, job: FaxJob) -> None:
        """Move a failed job's files back into the outgoing folder so it is sent again."""
        _move_job(job, self.folder)
        logger.info("Retry requested for %s", job.xml_path.name)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._load_pending()
                self.load_history()
                self._scan()
            except Exception as e:
                logger.error("WinRx scan error: %s", e)
            try:
                self._check_pending()
            except Exception as e:
                logger.error("WinRx pending-job check error: %s", e)
            if self._log_changed and self.on_log_changed:
                self._log_changed = False
                self.on_log_changed()
            self._stop_event.wait(self.interval)

    # ── Windows Fax jobs still in progress ───────────────────────────────────

    def _load_pending(self) -> None:
        """Resume tracking jobs submitted before FaxBridge was restarted."""
        if not self.in_progress_dir.exists():
            return
        for note in self.in_progress_dir.glob("*.job"):
            try:
                info = json.loads(note.read_text(encoding="utf-8"))
                xml_path = self.in_progress_dir / info["xml"]
                if xml_path.stem in self._pending or not xml_path.is_file():
                    continue
                job = parse_job(xml_path)
                job.fax_num = info.get("fax_num", job.fax_num)
                if info.get("doc"):
                    job.doc_path = self.in_progress_dir / info["doc"]
                self._pending[job.xml_path.stem] = [job, info["win_job_id"], info.get("tiff", ""), ""]
                logger.info("Resumed tracking %s (%s)", job.xml_path.name, _job_label(info["win_job_id"]))
                # Notify UI immediately so the row is visible before the first poll
                if self.on_progress:
                    self.on_progress(job, "Sending", f"Resumed ({_job_label(info['win_job_id'])})")
            except Exception as e:
                logger.warning("Could not resume %s: %s", note.name, e)

    def load_history(self) -> None:
        """Reconcile job folder states with the outgoing tab and WinRx send log."""
        jobs = {}
        queued = {path.stem for path in self.folder.glob("*.xml")}
        locations = (
            (self.folder / "Failed", "*.xml", "Failed"),
            (self.folder / "Sent", "*.xml", "Sent"),
            (self.folder / "Sent", "*/*.xml", "Sent"),
            (self.in_progress_dir, "*.xml", IN_PROGRESS),
        )
        for folder, pattern, status in locations:
            for path in folder.glob(pattern):
                if path.stem in queued:
                    continue
                try:
                    mtime = path.stat().st_mtime_ns
                except FileNotFoundError:
                    continue
                previous = jobs.get(path.stem)
                if status == IN_PROGRESS or previous is None or mtime >= previous[1]:
                    jobs[path.stem] = (path, mtime, status)

        for stem, entry in sorted(jobs.items(), key=lambda item: item[1][1]):
            path, _, status = entry
            show = self._folder_status.get(stem) != entry
            sync = self._synced_status.get(stem) != entry
            # Historical filenames without a Send ID cannot be matched safely.
            sync = sync and bool(send_id_from_filename(path.name))
            if not show and not sync:
                continue
            try:
                tracked = status == IN_PROGRESS and stem in self._pending
                job = self._pending[stem][0] if tracked else parse_job(path)
                if show:
                    if status == "Sent" and self.on_sent:
                        self.on_sent(job)
                    elif status == "Failed" and self.on_failed:
                        self.on_failed(job, "")
                    elif status == IN_PROGRESS and not tracked and self.on_progress:
                        self.on_progress(job, "Sending", "")
                    self._folder_status[stem] = entry
                if sync and self._update_winrx_status(
                    path, status, doc_path=job.doc_path, fax_num=job.fax_num, exact_id=True,
                ):
                    self._synced_status[stem] = entry
            except Exception as e:
                logger.warning("Could not reconcile outgoing job %s: %s", path.name, e)

    def _publish_move(self, job: FaxJob, status: str, detail: str = "") -> None:
        path = job.xml_path
        entry = (path, path.stat().st_mtime_ns, status)
        self._folder_status[path.stem] = entry
        if self._update_winrx_status(path, status, detail, job.doc_path, job.fax_num):
            self._synced_status[path.stem] = entry

    def _track(self, job: FaxJob, win_job_id: str, tiff: str) -> None:
        _move_job(job, self.in_progress_dir)
        note = self.in_progress_dir / f"{job.xml_path.stem}.job"
        note.write_text(json.dumps({
            "win_job_id": win_job_id,
            "xml": job.xml_path.name,
            "doc": job.doc_path.name if job.doc_path else "",
            "fax_num": job.fax_num,
            "tiff": tiff,
            "submitted": datetime.now().isoformat(timespec="seconds"),
        }), encoding="utf-8")
        self._pending[job.xml_path.stem] = [job, win_job_id, tiff, ""]

    def _check_pending(self) -> None:
        from outbound.modem import check_job, SENT, FAILED
        for stem, entry in list(self._pending.items()):
            job, win_job_id, tiff, last_state = entry
            if not job.xml_path.is_file():
                del self._pending[stem]
                continue
            try:
                if win_job_id.startswith(ringcentral.JOB_PREFIX):
                    state, detail = ringcentral.check_job(
                        self.config, win_job_id[len(ringcentral.JOB_PREFIX):])
                else:
                    state, detail = check_job(win_job_id)
            except Exception as e:
                logger.warning("Status check for %s (%s) failed: %s",
                               job.xml_path.name, _job_label(win_job_id), e)
                continue

            if state not in (SENT, FAILED):
                if state != last_state:
                    entry[3] = state
                    logger.info("%s: %s — %s", job.xml_path.name, state, detail)
                    if self.on_progress:
                        self.on_progress(job, state, detail)
                continue

            del self._pending[stem]
            (self.in_progress_dir / f"{stem}.job").unlink(missing_ok=True)
            if tiff:
                try:
                    os.unlink(tiff)
                except OSError:
                    pass
            xml_path = job.xml_path
            if state == SENT:
                logger.info("%s: sent — %s", xml_path.name, detail)
                self._finish_sent(job)
            else:
                logger.error("%s: failed — %s", xml_path.name, detail)
                self._finish_failed(job, detail)

    def _finish_sent(self, job: FaxJob) -> None:
        _move_job(job, self.folder / "Sent" / datetime.now().strftime("%Y-%m-%d"))
        self._publish_move(job, "Sent")
        if self.on_sent:
            self.on_sent(job)

    def _finish_failed(self, job: FaxJob, error: str) -> None:
        _move_job(job, self.folder / "Failed")
        self._publish_move(job, "Failed", error)
        if self.on_failed:
            self.on_failed(job, error)

    def _scan(self) -> None:
        if not self.folder.exists():
            return
        for xml_path in sorted(self.folder.glob("*.xml")):
            if self._stop_event.is_set():
                break
            # Wait briefly so WinRx finishes writing both files
            time.sleep(1.5)
            with _send_lock:
                if xml_path.is_file():   # not already sent by the monitor this one replaced
                    self._process(xml_path)

    def _process(self, xml_path: Path) -> None:
        # If the files couldn't be moved to InProgress/, don't upload the same fax again
        entry = self._pending.get(xml_path.stem)
        if entry and entry[1].startswith(ringcentral.JOB_PREFIX):
            return

        try:
            job = parse_job(xml_path)
        except Exception as e:
            logger.error("Could not parse %s: %s", xml_path.name, e)
            return

        if not job.fax_num:
            logger.warning("No fax number in %s — skipping", xml_path.name)
            return

        logger.info("Processing job %s → %s", xml_path.name, job.fax_num)

        # Ask user to confirm (and optionally edit) the fax number before sending
        if self.confirm_cb is not None:
            confirmed = self.confirm_cb(job)
            if confirmed is None:
                logger.info("User cancelled fax job %s", xml_path.name)
                return
            job.fax_num = confirmed

        try:
            queued = self._send(job)
        except Exception as e:
            logger.error("Failed to send %s: %s", xml_path.name, e)
            self._finish_failed(job, str(e))
            return

        if queued:
            win_job_id, tiff = queued
            self._track(job, win_job_id, tiff)
            self._publish_move(job, IN_PROGRESS)
            if self.on_progress:
                self.on_progress(job, "Sending", f"Queued — {_job_label(win_job_id)}")
        else:
            self._finish_sent(job)

    def _update_winrx_status(self, xml_path: Path, status: str,
                              note: str = "", doc_path: Optional[Path] = None,
                              fax_num: str = "", exact_id: bool = False) -> bool:
        try:
            from db.winrx import update_send_status
            stems = [s for s in (doc_path.stem if doc_path else "", xml_path.stem) if s]
            synced = update_send_status(
                self.config, send_id_from_filename(xml_path.name), status, note,
                fax_num=fax_num, stems=tuple(dict.fromkeys(stems)), exact_id=exact_id,
            )
            self._log_changed |= synced
            return synced
        except Exception as e:
            logger.warning("Could not update WinRx send status: %s", e)
            return False

    def _send(self, job: FaxJob) -> Optional[tuple[str, str]]:
        """Send the job. Returns (job_id, tiff_path) when Windows Fax or RingCentral is
        still working on it, or None when the send already finished."""
        method = getattr(self.config, "outbound_method", "SRFax")

        if method == "RingCentral/TELUS":
            files = []
            if job.coversheet:
                from outbound.coverpage import generate_cover_page
                files.append(generate_cover_page(
                    to_name=job.name or job.fax_num,
                    to_fax=job.fax_num,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=job.subject,
                    notes=job.note,
                    total_pages=1 + (1 if job.doc_path else 0),
                    logo_path=self.config.company_logo or None,
                ))
            if job.doc_path and job.doc_path.exists():
                files.append(str(job.doc_path))

            if not files:
                raise ValueError("No document to send")

            return ringcentral.JOB_PREFIX + ringcentral.send_fax(self.config, job.fax_num, files), ""

        elif method in ("srfax", "SRFax"):
            from outbound.srfax import send_fax

            access_id = self.config.srfax_access_id
            access_pwd = self.config.srfax_access_pwd
            caller_id = self.config.srfax_caller_id

            files = []
            if job.coversheet:
                from outbound.coverpage import generate_cover_page
                cover = generate_cover_page(
                    to_name=job.name or job.fax_num,
                    to_fax=job.fax_num,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=job.subject,
                    notes=job.note,
                    total_pages=1 + (1 if job.doc_path else 0),
                    logo_path=self.config.company_logo or None,
                )
                files.append(cover)
            if job.doc_path and job.doc_path.exists():
                files.append(str(job.doc_path))

            if not files:
                raise ValueError("No document to send (no cover page, no attachment)")

            ok, msg = send_fax(
                access_id=access_id,
                access_pwd=access_pwd,
                to_fax=job.fax_num,
                files=files,
                caller_id=caller_id,
                to_name=job.name,
            )
            if not ok:
                raise RuntimeError(f"SRFax send failed: {msg}")

        elif method in ("winfax", "Printer"):
            from outbound import winfax
            from outbound.coverpage import generate_cover_page

            files_to_print = []
            if job.coversheet:
                cover = generate_cover_page(
                    to_name=job.name or job.fax_num,
                    to_fax=job.fax_num,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=job.subject,
                    notes=job.note,
                    total_pages=1 + (1 if job.doc_path else 0),
                    logo_path=self.config.company_logo or None,
                )
                files_to_print.append(cover)
            if job.doc_path and job.doc_path.exists():
                files_to_print.append(str(job.doc_path))

            if not files_to_print:
                raise ValueError("No document to send")

            res = getattr(self.config, "fax_resolution", "standard")
            prefix = getattr(self.config, "fax_dial_prefix", "")
            for f in files_to_print:
                winfax.send(f, job.fax_num, self.config.printer_name,
                            resolution=res, dial_prefix=prefix)

        elif method in ("modem", "Windows Fax"):
            files: list[str] = []
            if job.coversheet:
                from outbound.coverpage import generate_cover_page
                cover = generate_cover_page(
                    to_name=job.name or job.fax_num,
                    to_fax=job.fax_num,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=job.subject,
                    notes=job.note,
                    total_pages=1 + (1 if job.doc_path else 0),
                    logo_path=self.config.company_logo or None,
                )
                files.append(cover)
            if job.doc_path and job.doc_path.exists():
                files.append(str(job.doc_path))

            if not files:
                raise ValueError("No document to send")

            from outbound.modem import _merge_to_tiff, submit_fax
            dpi_map = {"standard": 200, "fine": 300, "superfine": 400}
            dpi = dpi_map.get(getattr(self.config, "fax_resolution", "standard"), 200)
            tiff = _merge_to_tiff(files, dpi=dpi)
            try:
                win_job_id = submit_fax(
                    tiff, job.fax_num, job.name,
                    dial_prefix=getattr(self.config, "fax_dial_prefix", ""),
                )
            except Exception:
                try:
                    os.unlink(tiff)
                except OSError:
                    pass
                raise
            return win_job_id, tiff

        else:  # "brother" legacy or unrecognised → printer
            from outbound import brother
            from outbound.coverpage import generate_cover_page

            files_to_print = []
            if job.coversheet:
                cover = generate_cover_page(
                    to_name=job.name or job.fax_num,
                    to_fax=job.fax_num,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=job.subject,
                    notes=job.note,
                    total_pages=1 + (1 if job.doc_path else 0),
                    logo_path=self.config.company_logo or None,
                )
                files_to_print.append(cover)
            if job.doc_path and job.doc_path.exists():
                files_to_print.append(str(job.doc_path))

            if not files_to_print:
                raise ValueError("No document to send")

            res = getattr(self.config, "fax_resolution", "standard")
            for f in files_to_print:
                brother.print_file(f, self.config.printer_name, resolution=res)
            brother.fill_dialog(job.fax_num)
