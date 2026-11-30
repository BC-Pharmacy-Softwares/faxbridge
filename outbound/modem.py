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

# FAX_JOB_STATUS_ENUM values (FaxComEx / IFaxOutboundJob.Status)
_STATUS_PENDING      = 0x1
_STATUS_INPROGRESS   = 0x2
_STATUS_COMPLETED    = 0x8
_STATUS_FAILED       = 0x20
_STATUS_CANCELED     = 0x40
_STATUS_NO_LINE      = 0x100
_TERMINAL_STATUSES   = (_STATUS_COMPLETED, _STATUS_FAILED, _STATUS_CANCELED, _STATUS_NO_LINE)
_STATUS_NAMES = {
    _STATUS_PENDING:    "pending",
    _STATUS_INPROGRESS: "in progress",
    _STATUS_COMPLETED:  "completed",
    _STATUS_FAILED:     "failed",
    _STATUS_CANCELED:   "canceled",
    _STATUS_NO_LINE:    "no line",
}


def _wait_for_job(fax_server, job_id: str, timeout: int = 300) -> tuple[bool, str]:
    """Poll the outbound queue until the job reaches a terminal state.

    Returns (success, message).  A job that disappears from the queue before
    reaching a known failed state is assumed completed (Windows moves it to
    Sent Items).
    """
    import time

    logger.info("Modem: waiting for job %s (timeout %ds)", job_id, timeout)
    deadline = time.time() + timeout
    last_status = None

    while time.time() < deadline:
        try:
            jobs = fax_server.Folders.OutboundQueue.GetJobs()
            found = False
            for i in range(jobs.Count):
                job = jobs.Item(i + 1)
                if str(job.Id) == str(job_id):
                    found = True
                    status = int(job.Status)
                    if status != last_status:
                        logger.info("Modem: job %s status → %s (%#x)",
                                    job_id, _STATUS_NAMES.get(status, "unknown"), status)
                        last_status = status
                    if status == _STATUS_COMPLETED:
                        return True, "Sent"
                    if status in (_STATUS_FAILED, _STATUS_NO_LINE):
                        return False, f"Fax failed (modem status: {_STATUS_NAMES.get(status, f'{status:#x}')})"
                    if status == _STATUS_CANCELED:
                        return False, "Fax job canceled"
                    break  # still pending/in-progress — keep polling

            if not found:
                # Job left the outbound queue — Windows moved it to Sent Items
                logger.info("Modem: job %s no longer in outbound queue — assumed sent", job_id)
                return True, "Sent"

        except Exception as e:
            logger.debug("Modem: job poll error: %s", e)

        time.sleep(5)

    return False, f"Fax timed out after {timeout}s — check Windows Fax and Scan for job {job_id}"


def send_via_faxcomex(
    tiff_path: str,
    to_fax: str,
    to_name: str = "",
    device_name: str = "",
    wait_for_completion: bool = True,
    completion_timeout: int = 300,
) -> tuple[bool, str]:
    """Submit a TIFF fax job to the local Windows Fax Service.

    Returns (success, message).  When wait_for_completion=True (the default),
    blocks until the modem finishes dialling and Windows Fax Service confirms
    success or failure — required for WinRx to record the correct send status.

    Requires Windows Fax Service (fxssvc) to be running and at least one fax
    device (modem) configured in Windows Fax and Scan.
    """
    try:
        import win32com.client
    except ImportError:
        return False, "pywin32 not installed — required for modem sending"

    try:
        fax_server = win32com.client.Dispatch("FaxComEx.FaxServer")
        fax_server.Connect("")  # local machine

        doc = win32com.client.Dispatch("FaxComEx.FaxDocument")
        doc.Body = str(Path(tiff_path).resolve())

        digits = "".join(c for c in to_fax if c.isdigit() or c in "+-")
        doc.Recipients.Add(digits, to_name or digits)

        if device_name:
            try:
                devs = fax_server.GetDevices()
                for i in range(devs.Count):
                    dev = devs.Item(i + 1)
                    if device_name.lower() in dev.DeviceName.lower():
                        logger.debug("Modem: using device '%s'", dev.DeviceName)
                        break
            except Exception as e:
                logger.debug("Modem: device lookup skipped: %s", e)

        job_id = doc.Submit(fax_server.ServerName)
        logger.info("Modem: job %s submitted → %s", job_id, to_fax)

        if not wait_for_completion:
            return True, f"Submitted (job {job_id})"

        return _wait_for_job(fax_server, str(job_id), timeout=completion_timeout)

    except Exception as e:
        logger.error("Modem: FaxComEx error: %s", e)
        hint = ""
        msg = str(e)
        if "0x80040154" in msg or "not registered" in msg.lower():
            hint = " — Windows Fax Service may not be installed (run: fxssvc)"
        elif "device" in msg.lower() or "modem" in msg.lower():
            hint = " — check that the modem is enabled in Windows Fax and Scan"
        return False, f"Modem fax failed: {e}{hint}"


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
            device = getattr(self.config, "modem_fax_device_name", "")

            ok, msg = send_via_faxcomex(tiff_path, to_fax, to_name, device_name=device)
            if on_done:
                on_done(ok, msg)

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
