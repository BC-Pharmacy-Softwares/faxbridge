import json
import shutil
import logging
from pathlib import Path
from datetime import datetime
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def _convert_to_pdf(src: Path, dest: Path) -> None:
    from PIL import Image
    img = Image.open(src)
    frames = []
    try:
        while True:
            frames.append(img.copy().convert("RGB"))
            img.seek(img.tell() + 1)
    except EOFError:
        pass
    if not frames:
        frames = [img.convert("RGB")]
    frames[0].save(dest, format="PDF", save_all=True, append_images=frames[1:])


def _convert_to_tif(src: Path, dest: Path) -> None:
    from PIL import Image
    import fitz  # PyMuPDF
    doc = fitz.open(str(src))
    frames = []
    for page in doc:
        pix = page.get_pixmap(dpi=200)
        from PIL import Image as PILImage
        import io
        frames.append(PILImage.open(io.BytesIO(pix.tobytes("png"))))
    frames[0].save(dest, format="TIFF", save_all=True, append_images=frames[1:])

DEDUP_FILE_NAME = "fax-received.log"
MIN_FAX_BYTES = 1024  # anything smaller cannot be a valid fax image


class FaxCopier:
    def __init__(
        self,
        winrx_fax_folder: str,
        data_dir: Path,
        on_copied: Optional[Callable[[str, str], None]] = None,
        on_error: Optional[Callable[[str, str], None]] = None,
        save_format: str = "original",
    ):
        self.winrx_fax_folder = Path(winrx_fax_folder)
        self.dedup_file = data_dir / DEDUP_FILE_NAME
        self.on_copied = on_copied
        self.on_error = on_error
        self.save_format = save_format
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

    def already_copied(self, path: Path) -> bool:
        return self._dedup_key(path) in self._dedup

    def copy(self, src: Path, force: bool = False) -> bool:
        """Copy fax file to WinRx folder. Returns True if copied."""
        if not str(self.winrx_fax_folder):
            raise ValueError("WinRx fax folder not configured")

        self.winrx_fax_folder.mkdir(parents=True, exist_ok=True)

        try:
            src_size = src.stat().st_size
        except OSError:
            src_size = 0
        if src_size < MIN_FAX_BYTES:
            logger.warning("Skipping corrupt/empty fax (%d bytes): %s", src_size, src.name)
            return False

        key = self._dedup_key(src)
        if not force and key in self._dedup:
            logger.debug("Skipping duplicate: %s", src.name)
            return False

        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        suffix = src.suffix.lower()
        if self.save_format == "pdf":
            out_suffix = ".pdf"
        elif self.save_format == "tif":
            out_suffix = ".tif"
        else:
            out_suffix = suffix
        dest_name = f"FAXBRIDGE{stamp}_{src.stem}{out_suffix}"
        dest = self.winrx_fax_folder / dest_name

        try:
            converted = False
            if self.save_format == "pdf" and suffix in (".tif", ".tiff"):
                _convert_to_pdf(src, dest)
                converted = True
            elif self.save_format == "tif" and suffix == ".pdf":
                _convert_to_tif(src, dest)
                converted = True
            if not converted:
                shutil.copy2(src, dest)
            self._dedup[key] = {
                "dest": dest_name,
                "ts": datetime.now().isoformat(),
            }
            self._save_dedup()
            logger.info("Copied %s → %s", src.name, dest_name)
            if self.on_copied:
                self.on_copied(str(src), str(dest))
            return True
        except Exception as e:
            logger.error("Failed to copy %s: %s", src.name, e)
            if self.on_error:
                self.on_error(str(src), str(e))
            return False
