"""OCR engine for received fax files.

Fast path:  PyMuPDF text extraction (zero extra deps; works for text-layer PDFs).
Fallback:   rapidocr-onnxruntime (pure Python, pip-installable, ~30 MB models).
            Install via the Settings tab → OCR section, or:
              pip install rapidocr-onnxruntime
"""
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _has_rapidocr() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _extract_via_pymupdf(path: Path) -> str:
    import fitz
    doc = fitz.open(str(path))
    pages = [page.get_text("text") for page in doc]
    doc.close()
    return "\n".join(pages)


def _rasterise_pages(path: Path, dpi: int = 200) -> list:
    """Return a list of numpy arrays (one per page/frame), RGB."""
    import fitz
    import numpy as np
    from PIL import Image

    doc = fitz.open(str(path))
    frames = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        frames.append(np.array(img))
    doc.close()
    return frames


def _rasterise_tif(path: Path) -> list:
    import numpy as np
    from PIL import Image

    img = Image.open(str(path))
    frames = []
    try:
        while True:
            frames.append(np.array(img.copy().convert("RGB")))
            img.seek(img.tell() + 1)
    except EOFError:
        pass
    return frames


def _ocr_rapidocr(frames: list) -> str:
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    all_text = []
    for frame in frames:
        result, _ = engine(frame)
        if result:
            all_text.append("\n".join(line[1] for line in result))
    return "\n".join(all_text)


def extract_text(path: Path) -> tuple[str, str]:
    """Return (text, method).

    method is one of: 'pymupdf', 'rapidocr', 'not-installed', 'error', 'unsupported'.
    """
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        try:
            text = _extract_via_pymupdf(path)
            if len(text.strip()) > 50:
                logger.debug("OCR via PyMuPDF text layer: %s", path.name)
                return text, "pymupdf"
        except Exception as e:
            logger.warning("PyMuPDF text extraction failed: %s", e)

        if not _has_rapidocr():
            logger.warning("rapidocr not installed; cannot OCR image PDF: %s", path.name)
            return "", "not-installed"

        try:
            frames = _rasterise_pages(path)
            text   = _ocr_rapidocr(frames)
            logger.debug("OCR via rapidocr (PDF): %s", path.name)
            return text, "rapidocr"
        except Exception as e:
            logger.error("rapidocr failed: %s", e)
            return "", "error"

    elif suffix in (".tif", ".tiff"):
        if not _has_rapidocr():
            logger.warning("rapidocr not installed; cannot OCR TIF: %s", path.name)
            return "", "not-installed"

        try:
            frames = _rasterise_tif(path)
            text   = _ocr_rapidocr(frames)
            logger.debug("OCR via rapidocr (TIF): %s", path.name)
            return text, "rapidocr"
        except Exception as e:
            logger.error("rapidocr TIF failed: %s", e)
            return "", "error"

    return "", "unsupported"


def ocr_engine_status() -> dict:
    """Return {'installed': bool, 'label': str} for display in Settings."""
    if _has_rapidocr():
        try:
            import rapidocr_onnxruntime
            ver = getattr(rapidocr_onnxruntime, "__version__", "?")
        except Exception:
            ver = "?"
        return {"installed": True, "label": f"rapidocr-onnxruntime {ver} — ready"}
    return {"installed": False, "label": "Not installed  (image-only faxes cannot be OCR'd)"}
