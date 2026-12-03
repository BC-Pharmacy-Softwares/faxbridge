import tempfile
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as rl_canvas

logger = logging.getLogger(__name__)

# Faxes are converted to 1-bit black & white: greys dither into noise, so
# everything is drawn in solid black on white.
INK = colors.black
PAPER = colors.white


def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Word-wrap text to fit width, measured with the real font metrics."""
    lines: list[str] = []
    for para in (text or "").split("\n"):
        words, line = para.split(), ""
        if not words:
            lines.append("")
            continue
        for word in words:
            trial = f"{line} {word}".strip()
            if stringWidth(trial, font, size) <= width:
                line = trial
                continue
            if line:
                lines.append(line)
            while stringWidth(word, font, size) > width:  # break very long tokens
                cut = len(word)
                while cut > 1 and stringWidth(word[:cut], font, size) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines


CREDIT = "Sent with FaxBridge  ·  Powered by PharmAid  ·  www.pharmaid.ca"
_MARK_NAME = "pharmaid_mark_fax.png"


def _mark_path() -> Optional[Path]:
    here = Path(__file__).resolve().parent
    for p in (here.parent / "assets" / _MARK_NAME, here / _MARK_NAME):
        if p.exists():
            return p
    return None


def _draw_credit(c, right_x: float, y: float) -> None:
    """Small right-aligned 'Powered by PharmAid' line with the black logomark."""
    size = 7.5
    c.setFillColor(INK)
    c.setFont("Helvetica", size)
    text_w = stringWidth(CREDIT, "Helvetica", size)
    c.drawString(right_x - text_w, y, CREDIT)
    mark = _mark_path()
    if mark:
        mh = 11
        try:
            c.drawImage(str(mark), right_x - text_w - mh - 5, y - 2.5,
                        width=mh, height=mh, preserveAspectRatio=True, mask="auto")
        except Exception as e:
            logger.warning("Could not draw PharmAid mark: %s", e)


def _field(c, x: float, y: float, width: float, label: str, value: str,
           size: float = 11, max_lines: int = 2) -> float:
    """Small caps label over a wrapped value. Returns the y below the field."""
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 7.5)
    c.drawString(x, y, " ".join(label.upper()))  # letter-spaced label
    y -= size + 5
    c.setFont("Helvetica", size)
    lines = _wrap(value or "—", "Helvetica", size, width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip() + "…"
    for line in lines:
        c.drawString(x, y, line)
        y -= size + 3
    return y


def generate_cover_page(
    to_name: str,
    to_fax: str,
    from_name: str,
    company_name: str,
    company_address: str = "",
    company_phone: str = "",
    company_fax: str = "",
    re: str = "",
    notes: str = "",
    total_pages: int = 1,
    logo_path: Optional[str] = None,
    output_path: Optional[str] = None,
) -> str:
    """Generate a cover page PDF. Returns path to the generated file."""
    if output_path is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False, prefix="faxcover_")
        output_path = tmp.name
        tmp.close()

    c = rl_canvas.Canvas(output_path, pagesize=LETTER)
    w, h = LETTER
    m = 0.75 * inch
    content_w = w - 2 * m

    # ── Header: pharmacy identity left, FAX badge right ──────────────────────
    top = h - m
    badge_w, badge_h = 1.55 * inch, 0.95 * inch
    c.setFillColor(INK)
    c.rect(w - m - badge_w, top - badge_h, badge_w, badge_h, stroke=0, fill=1)
    c.setFillColor(PAPER)
    c.setFont("Helvetica-Bold", 34)
    c.drawCentredString(w - m - badge_w / 2, top - badge_h / 2 - 12, "FAX")

    text_x = m
    if logo_path and Path(logo_path).exists():
        try:
            c.drawImage(logo_path, m, top - badge_h, width=0.95 * inch, height=badge_h,
                        preserveAspectRatio=True, mask="auto", anchor="w")
            text_x = m + 1.1 * inch
        except Exception as e:
            logger.warning("Could not draw logo: %s", e)

    name_w = w - m - badge_w - 0.25 * inch - text_x
    c.setFillColor(INK)
    name_lines = _wrap(company_name or "", "Helvetica-Bold", 20, name_w)[:2]
    y = top - 20
    c.setFont("Helvetica-Bold", 20)
    for line in name_lines:
        c.drawString(text_x, y, line)
        y -= 23
    c.setFont("Helvetica", 9.5)
    if company_address:
        c.drawString(text_x, y, company_address)
        y -= 13
    contact = "   ".join(p for p in (
        f"Tel {company_phone}" if company_phone else "",
        f"Fax {company_fax}" if company_fax else "",
    ) if p)
    if contact:
        c.drawString(text_x, y, contact)
        y -= 13

    y = min(top - badge_h, y + 9) - 0.22 * inch
    c.setStrokeColor(INK)
    c.setLineWidth(3)
    c.line(m, y, w - m, y)

    # ── Recipient: the most important thing on the page ──────────────────────
    y -= 0.42 * inch
    c.setFont("Helvetica-Bold", 7.5)
    c.drawString(m, y, " ".join("TO"))
    y -= 24
    c.setFont("Helvetica-Bold", 20)
    for line in _wrap(to_name or to_fax or "", "Helvetica-Bold", 20, content_w)[:2]:
        c.drawString(m, y, line)
        y -= 24
    c.setFont("Helvetica", 12)
    if to_fax:
        c.drawString(m, y + 4, f"Fax {to_fax}")
        y -= 14

    # ── Details grid ─────────────────────────────────────────────────────────
    y -= 0.3 * inch
    c.setLineWidth(0.75)
    c.line(m, y + 14, w - m, y + 14)
    col_w = (content_w - 0.3 * inch) / 3
    cols = [m, m + col_w + 0.15 * inch, m + 2 * (col_w + 0.15 * inch)]
    row_top = y
    bottoms = [
        _field(c, cols[0], row_top, col_w, "From", from_name or company_name),
        _field(c, cols[1], row_top, col_w, "Date", datetime.now().strftime("%B %d, %Y  %H:%M")),
        _field(c, cols[2], row_top, col_w, "Pages", f"{total_pages} including cover"),
    ]
    y = min(bottoms) - 0.15 * inch
    y = _field(c, m, y, content_w, "Regarding", re, size=12, max_lines=3)

    # ── Reply callout ────────────────────────────────────────────────────────
    if company_fax:
        y -= 0.2 * inch
        box_h = 0.5 * inch
        c.setLineWidth(1.5)
        c.rect(m, y - box_h, content_w, box_h, stroke=1, fill=0)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(m + 0.18 * inch, y - box_h / 2 - 4, "Please reply by fax to")
        c.setFont("Helvetica-Bold", 16)
        c.drawRightString(w - m - 0.18 * inch, y - box_h / 2 - 5.5, company_fax)
        y -= box_h

    # ── Message ──────────────────────────────────────────────────────────────
    footer_top = m + 0.85 * inch
    if notes:
        y -= 0.4 * inch
        c.setFont("Helvetica-Bold", 7.5)
        c.drawString(m, y, " ".join("MESSAGE"))
        y -= 18
        c.setFont("Helvetica", 11.5)
        for line in _wrap(notes, "Helvetica", 11.5, content_w):
            if y < footer_top + 0.2 * inch:
                break
            c.drawString(m, y, line)
            y -= 16

    # ── Footer: legible confidentiality notice ───────────────────────────────
    c.setLineWidth(3)
    c.line(m, footer_top, w - m, footer_top)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(m, footer_top - 15, "CONFIDENTIAL — PERSONAL HEALTH INFORMATION")
    c.setFont("Helvetica", 8)
    notice = ("This fax is intended only for the recipient named above. If you received it in error, "
              "please notify the sender immediately by phone or fax and destroy all pages. "
              "Any review, distribution or copying is prohibited.")
    ny = footer_top - 28
    for line in _wrap(notice, "Helvetica", 8, content_w):
        c.drawString(m, ny, line)
        ny -= 10

    _draw_credit(c, w - m, m - 0.22 * inch)

    c.save()
    logger.info("Cover page generated: %s", output_path)
    return output_path
