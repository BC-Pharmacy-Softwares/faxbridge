"""RingCentral fax API (sold by TELUS as Business Connect).

Sign-in is RingCentral's JWT flow: a Client ID and Client Secret from a
"REST API App", plus a JWT credential created by the user whose extension owns
the fax number. App scopes: Faxes, ReadMessages.

Docs: https://developers.ringcentral.com/guide/messaging/fax/sending-faxes
"""
import base64
import http.client
import json
import logging
import mimetypes
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from outbound.modem import FAILED, SENDING, SENT, WAITING

logger = logging.getLogger(__name__)

FAX_PATH = "/restapi/v1.0/account/~/extension/~/fax"
STORE_PATH = "/restapi/v1.0/account/~/extension/~/message-store"
JOB_PREFIX = "rc:"     # marks RingCentral IDs in the outgoing monitor's job notes
SEND_ATTEMPTS = 3


class RingCentralError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# Shared by every caller: RingCentral allows only a few sign-ins a minute, and
# calling during a rate-limit penalty restarts the penalty.
_tokens: dict = {}          # (server, client_id, secret, jwt) → (token, expires_at)
_token_lock = threading.Lock()
_blocked_until = 0.0


def _server(config) -> str:
    return config.ringcentral_server.strip().rstrip("/")


def _error_text(error: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(error.read().decode())
        return body.get("message") or body.get("error_description") or body.get("error")
    except Exception:
        return str(error.reason)


def _open(request: urllib.request.Request, timeout: int) -> bytes:
    global _blocked_until
    wait = _blocked_until - time.monotonic()
    if wait > 0:
        raise RingCentralError(f"RingCentral rate limit — waiting {int(wait) + 1}s", 429)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            retry_after = str(e.headers.get("Retry-After") or "")
            _blocked_until = time.monotonic() + (int(retry_after) if retry_after.isdigit() else 30)
        raise RingCentralError(f"RingCentral error {e.code}: {_error_text(e)}", e.code) from e
    except (OSError, http.client.HTTPException) as e:
        raise RingCentralError(f"Could not reach RingCentral: {e}") from e


def _token(config, refresh: bool = False) -> str:
    client_id = config.ringcentral_client_id.strip()
    secret = config.ringcentral_client_secret.strip()
    jwt = config.ringcentral_jwt.strip()
    if not (client_id and secret and jwt):
        raise RingCentralError("RingCentral Client ID, Client Secret and JWT are not all set", 400)
    key = (_server(config), client_id, secret, jwt)
    with _token_lock:
        cached = _tokens.get(key)
        if cached and not refresh and time.monotonic() < cached[1]:
            return cached[0]
        basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
        request = urllib.request.Request(
            _server(config) + "/restapi/oauth/token",
            data=urllib.parse.urlencode({
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": jwt,
            }).encode(),
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        data = json.loads(_open(request, 30))
        expires = time.monotonic() + int(data.get("expires_in", 3600)) - 60
        _tokens[key] = (data["access_token"], expires)
        return data["access_token"]


def _api(config, method: str, url: str, data: Optional[bytes] = None,
         content_type: str = "", timeout: int = 60) -> bytes:
    for refresh in (False, True):
        request = urllib.request.Request(url, data=data, method=method)
        # "unredirected": the token is not passed on if a download redirects elsewhere
        request.add_unredirected_header("Authorization", "Bearer " + _token(config, refresh))
        if content_type:
            request.add_header("Content-Type", content_type)
        try:
            return _open(request, timeout)
        except RingCentralError as e:
            if e.status != 401 or refresh:
                raise


# ── Sending ──────────────────────────────────────────────────────────────────

def e164(number: str) -> str:
    """+1XXXXXXXXXX for a North American number; other numbers must start with +."""
    digits = "".join(c for c in number if c.isdigit())
    if number.strip().startswith("+") and len(digits) >= 8:
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    raise RingCentralError(f"'{number}' is not a 10-digit fax number", 400)


def _multipart(number: str, files: list[str]) -> tuple[bytes, str]:
    boundary = "faxbridge" + uuid.uuid4().hex
    meta = {"to": [{"phoneNumber": number}], "faxResolution": "High",
            "coverIndex": 0}   # 0 = no RingCentral cover page; FaxBridge makes its own
    parts = [("json", "request.json", "application/json", json.dumps(meta).encode())]
    for i, path in enumerate(files, 1):
        p = Path(path)
        # Generic names: file names can hold patient names, and RingCentral rejects some characters
        parts.append(("attachment", f"document{i}{p.suffix.lower()}",
                      mimetypes.guess_type(p.name)[0] or "application/octet-stream",
                      p.read_bytes()))
    body = b"".join(
        (f"--{boundary}\r\n"
         f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
         f"Content-Type: {ctype}\r\n\r\n").encode() + content + b"\r\n"
        for name, filename, ctype, content in parts
    ) + f"--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def send_fax(config, to_fax: str, files: list[str]) -> str:
    """Queue one fax and return RingCentral's message ID.

    The upload is repeated only when RingCentral clearly refused it (rate limit).
    After a timeout or server error the fax may already be queued, and sending
    again could deliver patient information twice.
    """
    body, content_type = _multipart(e164(to_fax), files)
    _token(config)   # report sign-in problems before anything is uploaded
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            response = _api(config, "POST", _server(config) + FAX_PATH, body, content_type, 180)
            message_id = str(json.loads(response)["id"])
            logger.info("RingCentral queued fax %s → %s", message_id, to_fax)
            return message_id
        except (RingCentralError, ValueError, KeyError) as e:
            status = getattr(e, "status", 0)
            if status == 429 and attempt < SEND_ATTEMPTS:
                time.sleep(max(0.0, _blocked_until - time.monotonic()))
                continue
            if 400 <= status < 500:
                raise
            raise RingCentralError(
                "RingCentral did not confirm this fax. Check sent faxes in the TELUS app "
                f"before retrying. ({e})", status) from e


def check_job(config, message_id: str) -> tuple[str, str]:
    """(state, detail) for a queued fax — same contract as outbound.modem.check_job."""
    try:
        message = json.loads(_api(config, "GET", f"{_server(config)}{STORE_PATH}/{message_id}"))
    except RingCentralError as e:
        if e.status == 404:
            return WAITING, "RingCentral no longer lists this fax — check the TELUS app"
        raise
    status = message.get("messageStatus", "")
    if status in ("Sent", "Delivered"):
        return SENT, "Delivered — confirmed by RingCentral"
    if status in ("SendingFailed", "DeliveryFailed"):
        return FAILED, "RingCentral could not deliver this fax — check the number and retry"
    if status == "Queued":
        return SENDING, "RingCentral is sending"
    return WAITING, f"Waiting for RingCentral (status: {status or 'unknown'})"


def wait_for_job(config, message_id: str, timeout: int = 300, interval: int = 10) -> tuple[str, str]:
    """Poll check_job until finished or timeout; return the last (state, detail)."""
    deadline = time.monotonic() + timeout
    state, detail = SENDING, "Queued"
    while state not in (SENT, FAILED) and time.monotonic() < deadline:
        time.sleep(interval)
        try:
            state, detail = check_job(config, message_id)
        except Exception as e:
            logger.warning("RingCentral status check for %s failed: %s", message_id, e)
    return state, detail


# ── Receiving ────────────────────────────────────────────────────────────────

def list_inbound(config, since: datetime) -> list[dict]:
    """Received faxes since a UTC time, oldest first."""
    query = {"messageType": "Fax", "direction": "Inbound", "availability": "Alive",
             "dateFrom": since.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "perPage": 100}
    records, page = [], 1
    while True:
        url = f"{_server(config)}{STORE_PATH}?{urllib.parse.urlencode({**query, 'page': page})}"
        data = json.loads(_api(config, "GET", url))
        records += data.get("records", [])
        if page >= data.get("paging", {}).get("totalPages", 1):
            return sorted(records, key=lambda r: r.get("creationTime", ""))
        page += 1


def download(config, url: str) -> bytes:
    return _api(config, "GET", url, timeout=180)


def check_connection(config) -> None:
    """Sign in afresh and read the fax inbox; raises if either is refused."""
    _token(config, refresh=True)
    list_inbound(config, datetime.now(timezone.utc))


# ── Send Fax tab (same interface as the other senders) ───────────────────────

class RingCentralSender:
    def __init__(self, config):
        self.config = config

    def send(self, to_name: str, to_fax: str, re: str = "", notes: str = "",
             attachment: Optional[str] = None, include_cover: bool = True,
             on_done: Optional[Callable[[bool, str], None]] = None) -> None:
        threading.Thread(
            target=self._worker,
            args=(to_name, to_fax, re, notes, attachment, include_cover, on_done),
            daemon=True,
        ).start()

    def _worker(self, to_name, to_fax, re, notes, attachment, include_cover, on_done) -> None:
        cover_path = None
        try:
            files = []
            if include_cover:
                from outbound.coverpage import generate_cover_page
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
                    total_pages=1 + (1 if attachment else 0),
                    logo_path=self.config.company_logo or None,
                )
                files.append(cover_path)
            if attachment:
                files.append(attachment)
            if not files:
                raise ValueError("Nothing to send — enable cover page or attach a document.")

            message_id = send_fax(self.config, to_fax, files)
            state, detail = wait_for_job(self.config, message_id)
            if on_done:
                if state == SENT:
                    on_done(True, f"Sent — {detail}")
                elif state == FAILED:
                    on_done(False, detail)
                else:
                    on_done(True, "Queued with RingCentral, not yet confirmed — "
                                  "check sent faxes in the TELUS app")
        except Exception as e:
            logger.error("RingCentral send failed: %s", e)
            if on_done:
                on_done(False, str(e))
        finally:
            if cover_path:
                try:
                    os.unlink(cover_path)
                except OSError:
                    pass
