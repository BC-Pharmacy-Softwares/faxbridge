"""OCR engine for received fax files.

Fast path:  PyMuPDF text extraction (zero extra deps; works for text-layer PDFs).
Fallback:   rapidocr-onnxruntime (bundled in the exe; pure Python ONNX models).
            All processing is local — no data leaves the machine (PIPA compliant).
"""
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def _patch_rapidocr_path() -> None:
    """When frozen by PyInstaller, rapidocr looks for models relative to its
    __file__ inside sys._MEIPASS.  collect_data_files() puts them there, so
    this is a no-op in a correctly built exe.  In a dev run __file__ is the
    real site-packages path and models are already next to the .py files."""
    pass  # no manual patching needed — RapidOCR uses __file__-relative paths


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


def _bbox_top(bbox) -> float:
    """Return the top-centre Y of a RapidOCR bounding box (4 corners, [[x,y],...])."""
    ys = [pt[1] for pt in bbox]
    return min(ys)


def _bbox_left(bbox) -> float:
    return min(pt[0] for pt in bbox)


def _layout_text(result, line_gap_ratio: float = 0.6, min_confidence: float = 0.3) -> str:
    """Reconstruct spatial reading order from RapidOCR detections.

    Groups detections into horizontal bands by Y position (top-to-bottom),
    then sorts each band left-to-right. This preserves multi-column layout
    so patient, prescriber and medication fields stay in readable order.

    line_gap_ratio: fraction of median line height used as the row-merge
    threshold — detections whose tops are within this distance of the
    current band's top are considered the same line.
    min_confidence: detections below this score are dropped.
    """
    # Filter low-confidence hits
    items = [(bbox, text, score) for bbox, text, score in result
             if (score or 0) >= min_confidence]
    if not items:
        return ""

    # Sort all detections top-to-bottom
    items.sort(key=lambda x: _bbox_top(x[0]))

    # Estimate median line height from bbox heights
    heights = []
    for bbox, _, _ in items:
        ys = [pt[1] for pt in bbox]
        heights.append(max(ys) - min(ys))
    median_h = sorted(heights)[len(heights) // 2] if heights else 20
    threshold = max(median_h * line_gap_ratio, 8)

    # Group into horizontal bands
    bands: list[list] = []
    for item in items:
        top = _bbox_top(item[0])
        if bands and abs(top - _bbox_top(bands[-1][0][0])) <= threshold:
            bands[-1].append(item)
        else:
            bands.append([item])

    # Within each band sort left-to-right, then join
    lines = []
    for band in bands:
        band.sort(key=lambda x: _bbox_left(x[0]))
        lines.append("  ".join(text for _, text, _ in band))

    return "\n".join(lines)


def _ocr_rapidocr(frames: list) -> str:
    from rapidocr_onnxruntime import RapidOCR
    # Let RapidOCR find its own models relative to its package __file__.
    # collect_data_files("rapidocr_onnxruntime") in the spec ensures the
    # model files are placed next to the package code in sys._MEIPASS.
    engine = RapidOCR()
    all_text = []
    for frame in frames:
        result, _ = engine(frame)
        if result:
            all_text.append(_layout_text(result))
    return "\n\n".join(all_text)


def extract_text(path: Path) -> tuple[str, str]:
    """Return (text, method).

    method: 'pymupdf' | 'rapidocr' | 'not-installed' | 'error:<msg>' | 'unsupported'
    The error variant embeds the exception message so callers can display it.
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
            logger.error("rapidocr PDF failed: %s", e)
            return "", f"error: {e}"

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
            return "", f"error: {e}"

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
