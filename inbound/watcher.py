from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".tif", ".tiff"}
SETTLE_SECONDS = 3.0    # file must be unchanged this long before it is copied
POLL_SECONDS = 1.0
RESCAN_SECONDS = 60.0   # safety net for missed events or failed copies


def _readable(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


class FaxEventHandler(FileSystemEventHandler):
    def __init__(self, watcher: "FaxWatcher"):
        super().__init__()
        self.watcher = watcher

    def on_created(self, event):
        if not event.is_directory:
            self.watcher.queue(Path(event.src_path))

    def on_modified(self, event):
        if not event.is_directory:
            self.watcher.queue(Path(event.src_path))

    def on_moved(self, event):
        # Some fax software writes to a temp file then renames it
        if not event.is_directory:
            self.watcher.queue(Path(event.dest_path))


class FaxWatcher:
    """Copies each new fax once, after the fax software has finished writing it."""

    def __init__(self, receive_folder: str, copier):
        self.receive_folder = receive_folder
        self.copier = copier
        self._observer: Observer | None = None
        self._pending: dict[Path, tuple | None] = {}   # path → ((size, mtime), first seen)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._clock = time.monotonic

    @property
    def is_running(self) -> bool:
        return self._observer is not None and self._observer.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        handler = FaxEventHandler(self)
        self._observer = Observer()
        self._observer.schedule(handler, self.receive_folder, recursive=False)
        self._observer.start()
        logger.info("Watching: %s", self.receive_folder)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="fax-settle")
        self._thread.start()
        self.queue_folder()

    def queue(self, path: Path) -> None:
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        with self._lock:
            if path not in self._pending:
                logger.info("New fax detected: %s", path.name)
                self._pending[path] = None

    def queue_folder(self) -> None:
        """Queue every fax in the folder that hasn't been copied yet."""
        folder = Path(self.receive_folder)
        try:
            paths = sorted(folder.iterdir())
        except OSError as e:
            logger.warning("Cannot read inbound folder %s: %s", folder, e)
            return
        for path in paths:
            if (path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
                    and not self.copier.already_copied(path)):
                self.queue(path)

    def _run(self) -> None:
        next_rescan = self._clock() + RESCAN_SECONDS
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.settle_pending()
                if self._clock() >= next_rescan:
                    self.queue_folder()
                    next_rescan = self._clock() + RESCAN_SECONDS
            except Exception:
                logger.exception("Inbound watcher loop error")

    def settle_pending(self) -> None:
        """Copy queued faxes whose size and timestamp have stopped changing."""
        with self._lock:
            items = list(self._pending.items())
        now = self._clock()
        ready: list[Path] = []
        for path, seen in items:
            try:
                st = path.stat()
            except OSError:
                with self._lock:
                    self._pending.pop(path, None)
                continue
            sig = (st.st_size, st.st_mtime_ns)
            if seen is None or seen[0] != sig:
                with self._lock:
                    self._pending[path] = (sig, now)
                continue
            if st.st_size == 0 or now - seen[1] < SETTLE_SECONDS:
                continue
            if not _readable(path):
                continue
            with self._lock:
                self._pending.pop(path, None)
            ready.append(path)

        for path in ready:
            if not self.copier.already_copied(path):
                self.copier.copy(path)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None
        with self._lock:
            self._pending.clear()
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=3)
            self._observer = None
            logger.info("Watcher stopped")

    def restart(self, receive_folder: str, copier) -> None:
        self.stop()
        self.receive_folder = receive_folder
        self.copier = copier
        self.start()
