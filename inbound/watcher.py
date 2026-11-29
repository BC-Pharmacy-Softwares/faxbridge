import logging
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".tif", ".tiff"}


class FaxEventHandler(FileSystemEventHandler):
    def __init__(self, copier):
        super().__init__()
        self.copier = copier

    def on_created(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        if path.suffix.lower() in SUPPORTED_EXTENSIONS:
            logger.info("New fax detected: %s", path.name)
            self.copier.copy(path)

    def on_moved(self, event):
        # Some fax software writes to a temp file then renames it
        if event.is_directory:
            return
        path = Path(event.dest_path)
        if path.suffix.lower() in SUPPORTED_EXTENSIONS:
            logger.info("New fax (moved): %s", path.name)
            self.copier.copy(path)


class FaxWatcher:
    def __init__(self, receive_folder: str, copier):
        self.receive_folder = receive_folder
        self.copier = copier
        self._observer: Observer | None = None

    @property
    def is_running(self) -> bool:
        return self._observer is not None and self._observer.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        handler = FaxEventHandler(self.copier)
        self._observer = Observer()
        self._observer.schedule(handler, self.receive_folder, recursive=False)
        self._observer.start()
        logger.info("Watching: %s", self.receive_folder)
        self._scan_existing()

    def _scan_existing(self) -> None:
        """Process any fax files already present in the folder at startup."""
        folder = Path(self.receive_folder)
        if not folder.exists():
            return
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
                logger.info("Found existing fax on startup: %s", path.name)
                self.copier.copy(path)

    def stop(self) -> None:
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
