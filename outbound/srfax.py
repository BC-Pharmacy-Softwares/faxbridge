"""SRFax cloud fax API sender.

Docs: https://www.srfax.com/srf-apis/
Endpoint: POST https://www.srfax.com/SRF_SecWebSvc.php

Credentials can come from:
  a) FaxBridge config (access_id / access_pwd set in Settings)
  b) WinRx SRFAX table (SRFAXSETTING1=access_id, SRFAXSETTING2=access_pwd,
     SRFAXSETTING3=caller_id/sender_fax) — read-only via pyodbc
"""
import base64
import json
import logging
import threading
from pathlib import Path
from typing import Callable, Optional

try:
    import urllib.request
    import urllib.parse
    HAS_URLLIB = True
except ImportError:
    HAS_URLLIB = False

logger = logging.getLogger(__name__)

SRFAX_ENDPOINT = "https://www.srfax.com/SRF_SecWebSvc.php"
SRFAX_RETRIES = 2


# ── Credential helper ────────────────────────────────────────────────────────

def load_credentials_from_winrx(server: str, db: str) -> dict:
    """Read SRFax credentials from the WinRx SRFAX table.

    Returns {"access_id", "access_pwd", "caller_id"} or empty dict on failure.
    """
    try:
        import pyodbc
    except ImportError:
        return {}

    try:
        conn_str = (
            "DRIVER={ODBC Driver 17 for SQL Server};"
            f"SERVER={server};DATABASE={db};Trusted_Connection=yes;"
        )
        with pyodbc.connect(conn_str, timeout=5) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT TOP 1 SRFAXSETTING1, SRFAXSETTING2, SRFAXSETTING3 FROM SRFAX"
            )
            row = cur.fetchone()
            if row:
                return {
                    "access_id":  (row[0] or "").strip(),
                    "access_pwd": (row[1] or "").strip(),
                    "caller_id":  (row[2] or "").strip(),
                }
    except Exception as e:
        logger.warning("Could not read SRFax credentials from WinRx: %s", e)
    return {}


# ── Low-level API call ───────────────────────────────────────────────────────

def _api_call(action: str, params: dict) -> dict:
    """POST a JSON action to the SRFax API. Returns the parsed response dict."""
    payload = json.dumps({"action": action, **params}).encode()
    req = urllib.request.Request(
        SRFAX_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _file_to_b64(path: str) -> tuple[str, str]:
    """Return (base64_content, file_type) for a PDF or TIF file."""
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    if ext in ("tif", "tiff"):
        file_type = "TIF"
    else:
        file_type = "PDF"
    with open(p, "rb") as f:
        return base64.b64encode(f.read()).decode(), file_type


# ── Send function ─────────────────────────────────────────────────────────────

def send_fax(
    access_id: str,
    access_pwd: str,
    to_fax: str,
    files: list[str],
    caller_id: str = "",
    to_name: str = "",
    sender_email: str = "",
) -> tuple[bool, str]:
    """Send files via SRFax API. Returns (success, message).

    to_fax: digits only or standard format; SRFax accepts NANP numbers.
    files:  list of local PDF or TIF file paths (max 5 per send).
    """
    if not access_id or not access_pwd:
        return False, "SRFax credentials not configured"
    if not files:
        return False, "No files to send"

    # Normalise fax number to digits
    fax_digits = "".join(c for c in to_fax if c.isdigit())
    # SRFax wants NANP numbers prefixed with 1 if 10 digits
    if len(fax_digits) == 10:
        fax_digits = "1" + fax_digits

    params: dict = {
        "access_id":    access_id,
        "access_pwd":   access_pwd,
        "sCallerID":    caller_id or "",
        "sToFaxNumber": fax_digits,
        "sFaxType":     "SINGLE",
        "sResponseFormat": "JSON",
    }
    if to_name:
        params["sToName"] = to_name
    if sender_email:
        params["sSenderEmail"] = sender_email

    # Attach files (SRFax supports up to 5 attachments)
    for i, f in enumerate(files[:5], start=1):
        content, ftype = _file_to_b64(f)
        params[f"sFileName_{i}"] = Path(f).name
        params[f"sFileContent_{i}"] = content
        params[f"sFileType_{i}"] = ftype

    for attempt in range(1, SRFAX_RETRIES + 1):
        try:
            resp = _api_call("Queue_Fax", params)
            if resp.get("Status") == "Success":
                queue_id = resp.get("Result", "")
                logger.info("SRFax queued OK — ID %s → %s", queue_id, to_fax)
                return True, f"Queued (ID {queue_id})"
            else:
                err = resp.get("Result", "Unknown error")
                logger.warning("SRFax attempt %d failed: %s", attempt, err)
                if attempt == SRFAX_RETRIES:
                    return False, f"SRFax error: {err}"
        except Exception as e:
            logger.warning("SRFax attempt %d exception: %s", attempt, e)
            if attempt == SRFAX_RETRIES:
                return False, str(e)

    return False, "Send failed after retries"


def get_fax_status(access_id: str, access_pwd: str, queue_id: str) -> dict:
    """Check the status of a queued fax. Returns the raw API response dict."""
    return _api_call("Get_Fax_Status", {
        "access_id":  access_id,
        "access_pwd": access_pwd,
        "sFaxDetailsID": queue_id,
    })


# ── Async wrapper (matches FaxSender.send() pattern) ─────────────────────────

class SRFaxSender:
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
        """Send via SRFax in a background thread."""
        t = threading.Thread(
            target=self._worker,
            args=(to_name, to_fax, re, notes, attachment, include_cover, on_done),
            daemon=True,
        )
        t.start()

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
        cover_path: Optional[str] = None
        try:
            from outbound.coverpage import generate_cover_page

            files_to_send: list[str] = []

            if include_cover:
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
                files_to_send.append(cover_path)

            if attachment:
                files_to_send.append(attachment)

            if not files_to_send:
                raise ValueError("Nothing to send — enable cover page or attach a document.")

            # Resolve credentials: config first, then WinRx SRFAX table
            access_id  = self.config.srfax_access_id
            access_pwd = self.config.srfax_access_pwd
            caller_id  = self.config.srfax_caller_id

            if not access_id and self.config.db_server:
                creds = load_credentials_from_winrx(
                    self.config.db_server, self.config.db_name)
                access_id  = creds.get("access_id", "")
                access_pwd = creds.get("access_pwd", "")
                caller_id  = caller_id or creds.get("caller_id", "")

            ok, msg = send_fax(
                access_id=access_id,
                access_pwd=access_pwd,
                to_fax=to_fax,
                files=files_to_send,
                caller_id=caller_id,
                to_name=to_name,
            )
            if on_done:
                on_done(ok, msg)
        except Exception as e:
            logger.error("SRFax send failed: %s", e)
            if on_done:
                on_done(False, str(e))
