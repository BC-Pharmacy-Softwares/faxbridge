"""Downloads faxes received on RingCentral (TELUS Business Connect).

Each fax is saved into the Inbound Fax Folder, so the existing watcher pushes it
to WinRx like any other fax. Nothing is changed or deleted on RingCentral.
"""
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from outbound import ringcentral

logger = logging.getLogger(__name__)

POLL_SECONDS = 60
FIRST_LOOKBACK = timedelta(hours=24)
MAX_LOOKBACK = timedelta(days=30)     # about as long as RingCentral keeps faxes
OVERLAP = timedelta(days=1)           # re-list recent faxes; IDs already saved are skipped
STATE_FILE = "ringcentral-received.json"
EXTENSIONS = {"application/pdf": ".pdf", "image/tiff": ".tif"}

# Saving settings replaces the inbox; only one instance may poll at a time.
_poll_lock = threading.Lock()


class RingCentralInbox:
    def __init__(self, config, data_dir: Path,
                 on_problem: Optional[Callable[[str], None]] = None):
        """on_problem gets a message while faxes can't be downloaded, "" once it clears."""
        self.config = config
        self.state_file = data_dir / STATE_FILE
        self.on_problem = on_problem
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="ringcentral-inbox").start()
        logger.info("RingCentral inbound started")

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        failures, shown = 0, ""
        while not self._stop.is_set():
            try:
                self.poll()
                problem = ""
            except Exception as e:
                problem = str(e)
                logger.warning("RingCentral inbound: %s", e)
            failures = failures + 1 if problem else 0
            # One failed check (network blip, rate limit) is not worth a warning
            if failures != 1 and problem != shown and not self._stop.is_set():
                shown = problem
                if self.on_problem:
                    self.on_problem(problem)
            self._stop.wait(POLL_SECONDS)

    def poll(self) -> int:
        """Save new faxes into the inbound folder. Returns how many were saved."""
        with _poll_lock:
            folder = self.config.fax_receive_folder
            if not folder or not Path(folder).is_dir():
                raise RuntimeError("Set the Inbound Fax Folder so received faxes can be saved")

            now = datetime.now(timezone.utc)
            state = self._load()
            if "from" not in state:
                state["from"] = (now - FIRST_LOOKBACK).isoformat()
                self._save(state)
            since = max(datetime.fromisoformat(state["from"]), now - MAX_LOOKBACK)
            done = state.setdefault("done", {})

            saved, errors = 0, []
            for message in ringcentral.list_inbound(self.config, since):
                message_id = str(message["id"])
                if message_id in done or self._stop.is_set():
                    continue
                try:
                    if not self._save_fax(message, Path(folder)):
                        continue
                except Exception as e:
                    errors.append(str(e))
                    continue
                done[message_id] = now.isoformat()
                self._save(state)
                saved += 1

            if errors:
                # "from" stays put so these faxes are listed again next time
                raise RuntimeError(
                    f"{len(errors)} received fax(es) not downloaded, will retry: {errors[-1]}")
            if not self._stop.is_set():
                state["from"] = (now - OVERLAP).isoformat()
            keep_after = (now - MAX_LOOKBACK - timedelta(days=5)).isoformat()
            state["done"] = {k: v for k, v in done.items() if v >= keep_after}
            self._save(state)
            return saved

    def _save_fax(self, message: dict, folder: Path) -> bool:
        documents = [a for a in message.get("attachments", [])
                     if a.get("contentType") in EXTENSIONS]
        if not documents:
            logger.warning("RingCentral fax %s has no document yet", message["id"])
            return False
        number = (message.get("from") or {}).get("phoneNumber", "")
        sender = "".join(c for c in number if c.isdigit()) or "unknown"
        for i, document in enumerate(documents):
            page_set = f"_{i + 1}" if i else ""
            dest = folder / f"RC_{sender}_{message['id']}{page_set}{EXTENSIONS[document['contentType']]}"
            # The watcher ignores .part files, so it only ever sees a complete fax
            part = dest.with_suffix(".part")
            part.write_bytes(ringcentral.download(self.config, document["uri"]))
            os.replace(part, dest)
            logger.info("RingCentral fax received → %s", dest.name)
        return True

    def _load(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        temp = self.state_file.with_suffix(".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temp, self.state_file)
