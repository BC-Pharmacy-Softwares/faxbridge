"""Background SRFax delivery-status poller.

Tracks queued SRFax IDs and polls Get_Fax_Status every POLL_INTERVAL seconds
until each fax reaches a terminal state (Sent / Failed / No Answer).
Notifies the Send Log tab via a callback so it can update badges live.
"""
import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

POLL_INTERVAL   = 30   # seconds between polls
TERMINAL_STATES = {"Sent", "Failed", "No Answer", "Error"}
MAX_POLLS       = 60   # give up after ~30 min per fax


class StatusPoller:
    """
    Usage:
        poller = StatusPoller(config, on_status=send_log_tab.update_srfax_status)
        poller.start()
        poller.track("123456")   # call after each send
    """

    def __init__(self, config, on_status: Callable[[str, str], None]):
        self._config   = config
        self._on_status = on_status
        self._pending: dict[str, int] = {}  # srfax_id → poll_count
        self._lock     = threading.Lock()
        self._stop     = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="srfax-status-poller")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def track(self, srfax_id: str) -> None:
        """Register an SRFax queue ID for status polling."""
        srfax_id = str(srfax_id or "").strip()
        if not srfax_id:
            return
        with self._lock:
            if srfax_id not in self._pending:
                self._pending[srfax_id] = 0
                logger.debug("StatusPoller: tracking %s", srfax_id)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(POLL_INTERVAL)
            if self._stop.is_set():
                break
            with self._lock:
                pending = dict(self._pending)
            if not pending:
                continue
            self._check(pending)

    def _check(self, pending: dict[str, int]) -> None:
        from outbound.srfax import get_fax_status
        from db.winrx import get_srfax_credentials

        access_id  = getattr(self._config, "srfax_access_id",  "")
        access_pwd = getattr(self._config, "srfax_access_pwd", "")
        if not access_id:
            access_id, access_pwd, _ = get_srfax_credentials(self._config)
        if not access_id or not access_pwd:
            return

        to_remove: list[str] = []

        for srfax_id, count in pending.items():
            try:
                resp = get_fax_status(access_id, access_pwd, srfax_id)
                # SRFax returns Result as a list of dicts or a string
                result = resp.get("Result", "")
                if isinstance(result, list) and result:
                    status = str(result[0].get("SentStatus", ""))
                elif isinstance(result, str):
                    status = result
                else:
                    status = ""

                if status:
                    logger.info("StatusPoller: %s → %s", srfax_id, status)
                    self._on_status(srfax_id, status)

                new_count = count + 1
                if status in TERMINAL_STATES or new_count >= MAX_POLLS:
                    to_remove.append(srfax_id)
                else:
                    with self._lock:
                        self._pending[srfax_id] = new_count

            except Exception as e:
                logger.warning("StatusPoller: error for %s: %s", srfax_id, e)
                # don't remove — retry next cycle

        with self._lock:
            for fid in to_remove:
                self._pending.pop(fid, None)
