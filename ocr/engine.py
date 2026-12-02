"""OCR engine for received fax files.

Fast path:  PyMuPDF text extraction (zero extra deps; works for text-layer PDFs).
Fallback:   rapidocr-onnxruntime (bundled in the exe; pure Python ONNX models).
            All processing is local — no data leaves the machine (PIPA compliant).

Structured output
-----------------
``extract_structured(path)`` returns an ``OCRDocument`` with per-detection
bounding boxes, confidence scores, page numbers and reading order.

Backward compatibility
----------------------
``extract_text(path)`` continues to work for callers that only need plain text.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Structured output data classes
# ---------------------------------------------------------------------------

@dataclass
class OCRDetection:
    """A single text region from OCR."""
    text: str
    page: int                    # 0-based page index
    bbox: list                   # [[x0,y0],[x1,y1],[x2,y2],[x3,y3]] in pixels
    bbox_norm: list              # same, normalised to [0,1] by page dimensions
    confidence: float            # 0.0–1.0; -1.0 if unknown (pymupdf text layer)
    reading_order: int           # sort index within the page (top-left → bottom-right)
    method: str                  # 'pymupdf' | 'rapidocr'
    is_low_confidence: bool = False   # True when confidence < LOW_CONF_THRESHOLD


@dataclass
class OCRPage:
    """All detections for one page."""
    page_index: int
    width: float                 # pixels at extraction DPI
    height: float
    method: str                  # 'pymupdf' | 'rapidocr' | 'empty'
    detections: list[OCRDetection] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Reconstruct page text in reading order."""
        ordered = sorted(self.detections, key=lambda d: d.reading_order)
        return "\n".join(d.text for d in ordered)


@dataclass
class OCRDocument:
    """Full structured OCR result for a document."""
    path: str
    pages: list[OCRPage] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)

    @property
    def method(self) -> str:
        methods = {p.method for p in self.pages if p.method not in ("empty", "")}
        if not methods:
            return "unsupported"
        if len(methods) == 1:
            return next(iter(methods))
        return "mixed"

    @property
    def all_detections(self) -> list[OCRDetection]:
        return [d for page in self.pages for d in page.detections]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

LOW_CONF_THRESHOLD = 0.40   # detections below this are flagged but kept
MIN_PYMUPDF_CHARS  = 50     # minimum chars to trust pymupdf text layer
RASTERISE_DPI      = 200    # DPI for page rasterisation


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _has_rapidocr() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _pymupdf_page_text(page) -> str:
    """Extract plain text from a PyMuPDF page."""
    return page.get_text("text")


def _pymupdf_page_structured(page, page_index: int) -> OCRPage:
    """Extract structured detections from a pymupdf text-layer page.

    Uses get_text('dict') to retrieve word positions.  Each word becomes an
    OCRDetection with a bounding box; confidence is -1.0 (not available from
    the text layer).
    """
    import fitz
    pw = page.rect.width
    ph = page.rect.height

    ocr_page = OCRPage(
        page_index=page_index,
        width=pw,
        height=ph,
        method="pymupdf",
    )

    # get_text('words') returns (x0, y0, x1, y1, word, block_no, line_no, word_no)
    words = page.get_text("words")
    if not words:
        return ocr_page

    order = 0
    for x0, y0, x1, y1, word_text, *_ in words:
        word_text = word_text.strip()
        if not word_text:
            continue
        bbox = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        bbox_norm = [
            [x0 / pw, y0 / ph], [x1 / pw, y0 / ph],
            [x1 / pw, y1 / ph], [x0 / pw, y1 / ph],
        ] if pw > 0 and ph > 0 else bbox

        ocr_page.detections.append(OCRDetection(
            text=word_text,
            page=page_index,
            bbox=bbox,
            bbox_norm=bbox_norm,
            confidence=-1.0,
            reading_order=order,
            method="pymupdf",
        ))
        order += 1

    return ocr_page


def _rasterise_pdf_pages(path: Path, dpi: int = RASTERISE_DPI) -> list:
    """Return list of (numpy_array_RGB, width_px, height_px) per page."""
    import fitz
    import numpy as np
    from PIL import Image

    doc = fitz.open(str(path))
    frames = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        frames.append((np.array(img), pix.width, pix.height))
    doc.close()
    return frames


def _rasterise_tif(path: Path) -> list:
    """Return list of (numpy_array_RGB, width_px, height_px) per TIFF frame."""
    import numpy as np
    from PIL import Image

    img = Image.open(str(path))
    frames = []
    try:
        while True:
            frame = img.copy().convert("RGB")
            frames.append((np.array(frame), frame.width, frame.height))
            img.seek(img.tell() + 1)
    except EOFError:
        pass
    return frames


def _bbox_top(bbox) -> float:
    return min(pt[1] for pt in bbox)


def _bbox_left(bbox) -> float:
    return min(pt[0] for pt in bbox)


def _rapidocr_page_structured(raw_result, page_index: int,
                               width: float, height: float) -> OCRPage:
    """Convert a RapidOCR page result into an OCRPage with detections.

    raw_result: list of [bbox, text, confidence] from rapidocr.
    Low-confidence detections are retained and flagged (not discarded).
    """
    ocr_page = OCRPage(
        page_index=page_index,
        width=width,
        height=height,
        method="rapidocr",
    )

    if not raw_result:
        ocr_page.method = "empty"
        return ocr_page

    # Sort top-to-bottom for reading order
    items = list(raw_result)
    items.sort(key=lambda x: _bbox_top(x[0]))

    # Estimate median line height for reading-order band grouping
    heights = []
    for bbox, _, _ in items:
        ys = [pt[1] for pt in bbox]
        heights.append(max(ys) - min(ys))
    median_h = sorted(heights)[len(heights) // 2] if heights else 20
    threshold = max(median_h * 0.6, 8)

    # Group into horizontal bands, then sort each band left-to-right
    bands: list[list] = []
    for item in items:
        top = _bbox_top(item[0])
        if bands and abs(top - _bbox_top(bands[-1][0][0])) <= threshold:
            bands[-1].append(item)
        else:
            bands.append([item])

    order = 0
    for band in bands:
        band.sort(key=lambda x: _bbox_left(x[0]))
        for bbox, text, score in band:
            conf = float(score) if score is not None else 0.0
            # Normalise bbox coordinates
            if width > 0 and height > 0:
                bbox_norm = [[pt[0] / width, pt[1] / height] for pt in bbox]
            else:
                bbox_norm = bbox
            ocr_page.detections.append(OCRDetection(
                text=str(text).strip(),
                page=page_index,
                bbox=bbox,
                bbox_norm=bbox_norm,
                confidence=conf,
                reading_order=order,
                method="rapidocr",
                is_low_confidence=(conf < LOW_CONF_THRESHOLD),
            ))
            order += 1

    return ocr_page


def _get_rapidocr_engine():
    """Return a RapidOCR engine instance (created once per process)."""
    if not hasattr(_get_rapidocr_engine, "_engine"):
        from rapidocr_onnxruntime import RapidOCR
        _get_rapidocr_engine._engine = RapidOCR()
    return _get_rapidocr_engine._engine


# ---------------------------------------------------------------------------
# Public structured API
# ---------------------------------------------------------------------------

def extract_structured(path: Path) -> OCRDocument:
    """Return an OCRDocument with per-detection structured information.

    Per-page strategy:
      - PDF with usable text layer → PyMuPDF structured extraction.
      - PDF image page (no text) → RapidOCR with per-page fallback.
      - TIFF → RapidOCR for all frames.
    """
    suffix = path.suffix.lower()
    doc = OCRDocument(path=str(path))

    if suffix == ".pdf":
        try:
            import fitz
            pdf = fitz.open(str(path))
            engine = _get_rapidocr_engine() if _has_rapidocr() else None

            for page_idx, page in enumerate(pdf):
                page_text = _pymupdf_page_text(page)
                if len(page_text.strip()) >= MIN_PYMUPDF_CHARS:
                    # Text layer is usable
                    ocr_page = _pymupdf_page_structured(page, page_idx)
                    doc.pages.append(ocr_page)
                elif engine is not None:
                    # Rasterise this page and run RapidOCR
                    pix = page.get_pixmap(dpi=RASTERISE_DPI, alpha=False)
                    import numpy as np
                    from PIL import Image
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    arr = np.array(img)
                    result, _ = engine(arr)
                    ocr_page = _rapidocr_page_structured(
                        result, page_idx, pix.width, pix.height)
                    doc.pages.append(ocr_page)
                else:
                    doc.pages.append(OCRPage(
                        page_index=page_idx,
                        width=float(page.rect.width),
                        height=float(page.rect.height),
                        method="empty",
                    ))
            pdf.close()
        except Exception as e:
            logger.error("PDF structured extraction failed: %s", e)

    elif suffix in (".tif", ".tiff"):
        if not _has_rapidocr():
            logger.warning("rapidocr not installed; cannot OCR TIF: %s", path.name)
            return doc
        try:
            engine = _get_rapidocr_engine()
            frames = _rasterise_tif(path)
            for page_idx, (arr, w, h) in enumerate(frames):
                result, _ = engine(arr)
                ocr_page = _rapidocr_page_structured(result, page_idx, w, h)
                doc.pages.append(ocr_page)
        except Exception as e:
            logger.error("TIF structured extraction failed: %s", e)

    return doc


# ---------------------------------------------------------------------------
# Backward-compatible plain-text API
# ---------------------------------------------------------------------------

def extract_text(path: Path) -> tuple[str, str]:
    """Return (text, method).  Backward-compatible entry point.

    method: 'pymupdf' | 'rapidocr' | 'mixed' | 'not-installed' |
            'error:<msg>' | 'unsupported'
    """
    suffix = path.suffix.lower()

    if suffix not in (".pdf", ".tif", ".tiff"):
        return "", "unsupported"

    if suffix in (".tif", ".tiff") and not _has_rapidocr():
        return "", "not-installed"

    try:
        doc = extract_structured(path)
        text = doc.text
        method = doc.method
        if not text.strip() and not _has_rapidocr():
            return "", "not-installed"
        return text, method
    except Exception as e:
        logger.error("extract_text failed: %s", e)
        return "", f"error:{e}"


# ---------------------------------------------------------------------------
# Settings status
# ---------------------------------------------------------------------------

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
