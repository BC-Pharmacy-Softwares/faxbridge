import json
import shutil
import logging
from pathlib import Path
from datetime import datetime
from typing import Callable, Optional

logger = logging.getLogger(__name__)

DEDUP_FILE_NAME = "fax-received.log"


class FaxCopier:
    def __init__(
        self,
        winrx_fax_folder: str,
        data_dir: Path,
        on_copied: Optional[Callable[[str, str], None]] = None,
        on_error: Optional[Callable[[str, str], None]] = None,
    ):
        self.winrx_fax_folder = Path(winrx_fax_folder)
        self.dedup_file = data_dir / DEDUP_FILE_NAME
        self.on_copied = on_copied
        self.on_error = on_error
        self._dedup: dict = self._load_dedup()

    def _load_dedup(self) -> dict:
        if self.dedup_file.exists():
            try:
                with open(self.dedup_file) as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_dedup(self) -> None:
        try:
            with open(self.dedup_file, "w") as f:
                json.dump(self._dedup, f, indent=2)
        except Exception as e:
            logger.warning("Could not save dedup log: %s", e)

    def _dedup_key(self, path: Path) -> str:
        try:
            return f"{path.name}:{path.stat().st_size}"
        except OSError:
            return path.name

    def copy(self, src: Path, force: bool = False) -> bool:
        """Copy fax file to WinRx folder. Returns True if copied."""
        if not str(self.winrx_fax_folder):
            raise ValueError("WinRx fax folder not configured")

        self.winrx_fax_folder.mkdir(parents=True, exist_ok=True)

        key = self._dedup_key(src)
        if not force and key in self._dedup:
            logger.debug("Skipping duplicate: %s", src.name)
            return False

        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        dest_name = f"POSFAX{stamp}_{src.name}"
        dest = self.winrx_fax_folder / dest_name

        try:
            shutil.copy2(src, dest)
            self._dedup[key] = {
                "dest": dest_name,
                "ts": datetime.now().isoformat(),
            }
            self._save_dedup()
            logger.info("Copied %s → %s", src.name, dest_name)
            if self.on_copied:
                self.on_copied(str(src), dest_name)
            return True
        except Exception as e:
            logger.error("Failed to copy %s: %s", src.name, e)
            if self.on_error:
                self.on_error(str(src), str(e))
            return False
