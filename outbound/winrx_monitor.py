"""
WinRx Outgoing Fax Monitor.

WinRx saves a pair of files to the outgoing fax folder:
  <name>.xml  — job metadata (FAXNUM, NAME, SUBJECT, NOTE, COVERSHEET)
  <name>.pdf  — the document to fax (optional; may be absent for cover-only jobs)

FaxBridge watches that folder, parses each XML, sends the fax, then moves
both files to a Sent/ or Failed/ subfolder.
"""
import logging
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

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


def _move(path: Path, subfolder: Path) -> None:
    subfolder.mkdir(parents=True, exist_ok=True)
    dest = subfolder / path.name
    try:
        path.rename(dest)
    except Exception as e:
        logger.warning("Could not move %s → %s: %s", path, dest, e)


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
    ):
        self.folder = Path(folder)
        self.config = config
        self.on_sent = on_sent
        self.on_failed = on_failed
        self.confirm_cb = confirm_cb
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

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

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._scan()
            except Exception as e:
                logger.error("WinRx scan error: %s", e)
            self._stop_event.wait(self.interval)

    def _scan(self) -> None:
        if not self.folder.exists():
            return
        for xml_path in sorted(self.folder.glob("*.xml")):
            if self._stop_event.is_set():
                break
            # Wait briefly so WinRx finishes writing both files
            time.sleep(1.5)
            self._process(xml_path)

    def _process(self, xml_path: Path) -> None:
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
            self._send(job)
            ts = datetime.now().strftime("%Y-%m-%d")
            sent_dir = self.folder / "Sent" / ts
            _move(job.xml_path, sent_dir)
            if job.doc_path and job.doc_path.exists():
                _move(job.doc_path, sent_dir)
            self._update_winrx_status(xml_path, "Sent",
                                       doc_path=job.doc_path, fax_num=job.fax_num)
            if self.on_sent:
                self.on_sent(job)
        except Exception as e:
            logger.error("Failed to send %s: %s", xml_path.name, e)
            failed_dir = self.folder / "Failed"
            _move(job.xml_path, failed_dir)
            if job.doc_path and job.doc_path.exists():
                _move(job.doc_path, failed_dir)
            self._update_winrx_status(xml_path, "Failed", str(e),
                                       doc_path=job.doc_path, fax_num=job.fax_num)
            if self.on_failed:
                self.on_failed(job, str(e))

    def _update_winrx_status(self, xml_path: Path, status: str,
                              note: str = "", doc_path: Optional[Path] = None,
                              fax_num: str = "") -> None:
        try:
            from db.winrx import update_send_status
            stems = []
            if doc_path:
                stems.append(doc_path.stem)
            if xml_path.stem not in stems:
                stems.append(xml_path.stem)
            update_send_status(self.config, stems, status, note, fax_num=fax_num)
        except Exception as e:
            logger.warning("Could not update WinRx send status: %s", e)

    def _send(self, job: FaxJob) -> None:
        method = getattr(self.config, "outbound_method", "SRFax")

        if method in ("srfax", "SRFax"):
            from outbound.srfax import send_fax, load_credentials_from_winrx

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
            from outbound.modem import ModemSender
            sender = ModemSender(self.config)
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

            # Use the TIFF converter + FaxComEx directly (synchronous for monitor)
            from outbound.modem import _merge_to_tiff, send_via_faxcomex
            dpi_map = {"standard": 200, "fine": 300, "superfine": 400}
            dpi = dpi_map.get(getattr(self.config, "fax_resolution", "standard"), 200)
            tiff = _merge_to_tiff(files, dpi=dpi)
            try:
                ok, msg = send_via_faxcomex(
                    tiff, job.fax_num, job.name,
                    device_name=getattr(self.config, "modem_fax_device_name", ""),
                )
                if not ok:
                    raise RuntimeError(msg)
            finally:
                try:
                    import os; os.unlink(tiff)
                except Exception:
                    pass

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
