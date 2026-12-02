"""Hardware modem fax sender — uses Windows Fax Service COM API (FaxComEx).

The PCI/COM modem (e.g. Conexant CX11252-11, Class 1) must be registered as a
Windows fax device.  Windows Fax Service handles T.30 protocol negotiation;
this module just converts documents to fax-compatible TIFF and submits the job.

Setup on the Windows PC:
  1. Control Panel → Windows Fax and Scan → Tools → Fax Settings
     → verify the modem appears as a fax device and is enabled.
  2. In FaxBridge Settings → Send Method = modem.

FaxComEx reference:
  https://learn.microsoft.com/en-us/windows/win32/fax/-mfax-fax-service-extended-com-api
"""
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)


# ── PDF / TIF → fax TIFF conversion ─────────────────────────────────────────

def _merge_to_tiff(paths: list[str], dpi: int = 200) -> str:
    """Merge one or more PDF/TIF files into a single multi-page TIFF (Group 4).

    Group 4 (CCITT) is the standard compression for T.30 fax. Pillow converts
    each page to 1-bit before saving. Returns the temp file path.
    """
    from PIL import Image
    import fitz  # PyMuPDF

    pages: list[Image.Image] = []

    for path in paths:
        ext = Path(path).suffix.lower()
        if ext in (".tif", ".tiff"):
            img = Image.open(path)
            try:
                while True:
                    pages.append(img.copy().convert("L"))
                    img.seek(img.tell() + 1)
            except EOFError:
                pass
        else:
            doc = fitz.open(path)
            mat = fitz.Matrix(dpi / 72, dpi / 72)
            for page in doc:
                pix = page.get_pixmap(matrix=mat, colorspace=fitz.csGRAY)
                img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                pages.append(img)
            doc.close()

    if not pages:
        raise ValueError("No pages to convert to TIFF")

    # 1-bit required for Group 4 compression
    bw_pages = [p.convert("1") for p in pages]

    tmp = tempfile.NamedTemporaryFile(suffix=".tif", delete=False)
    tmp.close()

    bw_pages[0].save(
        tmp.name,
        format="TIFF",
        save_all=True,
        append_images=bw_pages[1:],
        compression="group4",
        dpi=(dpi, dpi),
    )
    logger.debug("TIFF ready: %d page(s) at %d dpi → %s", len(bw_pages), dpi, tmp.name)
    return tmp.name


# ── Windows Fax Service COM (FaxComEx) ───────────────────────────────────────

# FAX_JOB_STATUS_ENUM bit flags (faxcomex.h). Status can combine flags,
# e.g. PAUSED and NOLINE are modifiers on top of PENDING.
FJS_PENDING          = 0x1
FJS_INPROGRESS       = 0x2
FJS_FAILED           = 0x8
FJS_PAUSED           = 0x10
FJS_NOLINE           = 0x20
FJS_RETRYING         = 0x40
FJS_RETRIES_EXCEEDED = 0x80
FJS_COMPLETED        = 0x100
FJS_CANCELED         = 0x200
FJS_CANCELING        = 0x400
FJS_ROUTING          = 0x800

# Job states reported to callers
SENDING, RETRYING, WAITING, SENT, FAILED = "Sending", "Retrying", "Waiting", "Sent", "Failed"
TERMINAL_STATES = (SENT, FAILED)


def classify_status(status: int) -> str:
    """Map a FaxComEx job Status bitmask to SENDING/RETRYING/WAITING/SENT/FAILED."""
    if status & FJS_COMPLETED:
        return SENT
    if status & (FJS_CANCELED | FJS_CANCELING | FJS_RETRIES_EXCEEDED | FJS_FAILED):
        return FAILED
    if status & FJS_RETRYING:
        return RETRYING
    if status & (FJS_PAUSED | FJS_NOLINE):
        return WAITING
    return SENDING


def _status_text(status: int) -> str:
    names = [n for flag, n in (
        (FJS_PENDING, "pending"), (FJS_INPROGRESS, "in progress"), (FJS_FAILED, "failed"),
        (FJS_PAUSED, "paused"), (FJS_NOLINE, "no line"), (FJS_RETRYING, "retrying"),
        (FJS_RETRIES_EXCEEDED, "retries exceeded"), (FJS_COMPLETED, "completed"),
        (FJS_CANCELED, "canceled"), (FJS_CANCELING, "canceling"), (FJS_ROUTING, "routing"),
    ) if status & flag]
    return ", ".join(names) or f"{status:#x}"


def _connect():
    """Connect to the local Windows Fax Service from the calling thread."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()  # required once per thread before using COM
    server = win32com.client.Dispatch("FaxComEx.FaxServer")
    server.Connect("")
    return server


def _norm_id(job_id) -> str:
    return str(job_id).strip().lower()


def _norm_nanp(digits: str) -> str:
    """Strip leading '1' country code from an 11-digit North American number.

    Windows Fax stores the dialled string (with prefix) as the recipient
    number, so '18882933691' and '8882933691' are the same subscriber.
    Comparing the last 10 digits handles both representations.
    """
    if len(digits) == 11 and digits.startswith("1"):
        return digits[1:]
    return digits


def dial_string(to_fax: str, prefix: str = "") -> str:
    """Digits of the fax number, with the configured dial prefix (e.g. '9,1') in front."""
    digits = "".join(c for c in to_fax if c.isdigit())
    prefix = "".join(c for c in (prefix or "") if c.isdigit() or c == ",")
    return prefix + digits


def submit_fax(tiff_path: str, to_fax: str, to_name: str = "",
               dial_prefix: str = "") -> str:
    """Queue a TIFF in the local Windows Fax Service; return the Windows job ID.

    Raises RuntimeError with a readable message if Windows refuses the job.
    """
    try:
        server = _connect()
        import win32com.client
        doc = win32com.client.Dispatch("FaxComEx.FaxDocument")
        doc.Body = str(Path(tiff_path).resolve())
        number = dial_string(to_fax, dial_prefix)
        doc.Recipients.Add(number, to_name or number)
        result = doc.Submit(server.ServerName)
    except ImportError:
        raise RuntimeError("pywin32 not installed — required for modem sending")
    except Exception as e:
        msg = str(e)
        hint = ""
        if "0x80040154" in msg or "not registered" in msg.lower():
            hint = " — Windows Fax Service may not be installed (run: fxssvc)"
        elif "device" in msg.lower() or "modem" in msg.lower():
            hint = " — check that the modem is enabled in Windows Fax and Scan"
        raise RuntimeError(f"Windows Fax refused the job: {e}{hint}")

    # Submit returns one job ID per recipient, as a list
    job_id = result[0] if isinstance(result, (list, tuple)) else result
    logger.info("Modem: job %s queued → %s", job_id, number)
    return _norm_id(job_id)


def check_job(job_id: str, to_fax: str = "") -> tuple[str, str]:
    """Return (state, detail) for a Windows Fax job.

    state is SENDING / RETRYING / WAITING while Windows still holds the job in
    its Outbox, SENT or FAILED once it is finished.

    to_fax is the dialled number; when supplied it is used as a secondary key
    when searching the Sent archive (Windows sometimes reassigns job IDs).
    """
    job_id = _norm_id(job_id)
    server = _connect()

    # ── 1. Still in the Outbox? ───────────────────────────────────────────────
    jobs = server.Folders.OutgoingQueue.GetJobs()
    for i in range(jobs.Count):
        job = jobs.Item(i + 1)
        if _norm_id(job.Id) != job_id:
            continue
        status = int(job.Status)
        state = classify_status(status)
        extended = (getattr(job, "ExtendedStatus", "") or "").strip()
        detail = extended or _status_text(status)
        if state == RETRYING:
            try:
                detail = f"{detail} — retry {int(job.Retries) + 1}, next at {job.ScheduledTime}"
            except Exception:
                pass
        logger.debug("Modem: job %s status %s (%#x) %s", job_id, state, status, detail)
        return state, detail

    # ── 2. Gone from Outbox — search the Sent archive ────────────────────────
    # Iterate the full archive (not just first 100) to confirm delivery.
    # Windows moves successfully sent jobs here; failed/cancelled jobs may
    # simply disappear — so NOT finding it here means FAILED, not SENT.
    to_digits = "".join(c for c in (to_fax or "") if c.isdigit())
    try:
        msgs = server.Folders.OutgoingArchive.GetMessages(0)   # 0 = no limit
        msgs.MoveFirst()
        while not msgs.AtEOF:
            m = msgs.Message
            if _norm_id(m.Id) == job_id:
                return SENT, f"Delivered — {m.Pages} page(s) at {m.TransmissionEnd}"
            # Secondary match: same destination number, sent recently (within 2 h)
            if to_digits:
                try:
                    m_digits = "".join(c for c in str(m.RecipientFaxNumber) if c.isdigit())
                    end_time = m.TransmissionEnd  # COM datetime
                    # Normalise both sides: strip leading '1' on 11-digit NANP numbers
                    # so that '18882933691' (dialled with prefix) == '8882933691' (original).
                    if m_digits[-10:] == to_digits[-10:] and len(to_digits) >= 10:
                        return SENT, f"Delivered (matched by fax number) — {m.Pages} page(s) at {end_time}"
                except Exception:
                    pass
            msgs.MoveNext()
    except Exception as e:
        logger.warning("Modem: could not read Sent archive for job %s: %s", job_id, e)

    # Job is gone from Outbox but NOT in Sent archive → it failed or was cancelled.
    logger.warning("Modem: job %s not in Outbox or Sent archive — treating as failed", job_id)
    return FAILED, "Not found in Windows Fax Sent Items — fax likely failed or was cancelled"


def wait_for_job(job_id: str, timeout: int = 300, interval: int = 5) -> tuple[str, str]:
    """Poll check_job until finished or timeout; return the last (state, detail)."""
    import time
    deadline = time.time() + timeout
    state, detail = SENDING, "Queued"
    while time.time() < deadline:
        try:
            state, detail = check_job(job_id)
        except Exception as e:
            logger.warning("Modem: status check for job %s failed: %s", job_id, e)
            detail = f"Status check failed: {e}"
        if state in TERMINAL_STATES:
            break
        time.sleep(interval)
    return state, detail


# ── Modem sender class ────────────────────────────────────────────────────────

class ModemSender:
    """Outbound fax via local hardware modem using Windows Fax Service COM API.

    Interface matches SRFaxSender / FaxSender so app.py can swap it in directly.
    """

    def __init__(self, config):
        self.config = config

    def send(
        self,
        to_name: str,
        to_fax: str,
        re: str = "",
        notes: str = "",
        attachment: Optional[str] = None,
        include_cover: bool = True,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        threading.Thread(
            target=self._worker,
            args=(to_name, to_fax, re, notes, attachment, include_cover, on_done),
            daemon=True,
        ).start()

    def _worker(
        self,
        to_name: str,
        to_fax: str,
        re: str,
        notes: str,
        attachment: Optional[str],
        include_cover: bool,
        on_done: Optional[Callable[[bool, str], None]],
    ) -> None:
        tiff_path: Optional[str] = None
        cover_path: Optional[str] = None

        try:
            files: list[str] = []

            if include_cover:
                from outbound.coverpage import generate_cover_page
                total = 1 + (1 if attachment else 0)
                cover_path = generate_cover_page(
                    to_name=to_name,
                    to_fax=to_fax,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=re,
                    notes=notes,
                    total_pages=total,
                    logo_path=self.config.company_logo or None,
                )
                files.append(cover_path)

            if attachment:
                files.append(attachment)

            if not files:
                raise ValueError("Nothing to send — enable cover page or attach a document.")

            dpi_map = {"standard": 200, "fine": 300, "superfine": 400}
            dpi = dpi_map.get(getattr(self.config, "fax_resolution", "standard"), 200)

            tiff_path = _merge_to_tiff(files, dpi=dpi)
            job_id = submit_fax(tiff_path, to_fax, to_name,
                                dial_prefix=getattr(self.config, "fax_dial_prefix", ""))
            state, detail = wait_for_job(job_id)
            if on_done:
                if state == SENT:
                    on_done(True, f"Sent — {detail}")
                elif state == FAILED:
                    on_done(False, detail)
                else:
                    on_done(True, f"Queued in Windows Fax ({state.lower()}: {detail}) — "
                                  "Windows will keep retrying; check its Outbox")

        except Exception as e:
            logger.error("ModemSender error: %s", e)
            if on_done:
                on_done(False, str(e))
        finally:
            for p in (tiff_path, cover_path):
                if p:
                    try:
                        os.unlink(p)
                    except Exception:
                        pass


# ── Helper: list fax devices visible to Windows Fax Service ──────────────────

def list_fax_devices() -> list[str]:
    """Return device names registered in the local Windows Fax Service."""
    try:
        import win32com.client
        fax = win32com.client.Dispatch("FaxComEx.FaxServer")
        fax.Connect("")
        devs = fax.GetDevices()
        names = []
        for i in range(devs.Count):
            dev = devs.Item(i + 1)
            names.append(dev.DeviceName)
        return names
    except Exception as e:
        logger.debug("list_fax_devices failed: %s", e)
        return []
