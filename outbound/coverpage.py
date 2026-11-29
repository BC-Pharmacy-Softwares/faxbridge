import tempfile
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.pdfgen import canvas as rl_canvas

logger = logging.getLogger(__name__)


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
    margin = 1.0 * inch

    # ── Header ──────────────────────────────────────────────────
    y = h - margin
    logo_w = 1.8 * inch
    logo_h = 0.9 * inch

    if logo_path and Path(logo_path).exists():
        try:
            c.drawImage(
                logo_path, margin, y - logo_h,
                width=logo_w, height=logo_h,
                preserveAspectRatio=True, mask="auto",
            )
        except Exception as e:
            logger.warning("Could not draw logo: %s", e)
            logo_path = None

    text_x = margin + logo_w + 0.25 * inch if logo_path else margin

    c.setFont("Helvetica-Bold", 14)
    c.setFillColor(colors.HexColor("#1E3A5F"))
    c.drawString(text_x, y - 0.22 * inch, company_name or "")

    c.setFont("Helvetica", 9)
    c.setFillColor(colors.black)
    if company_address:
        c.drawString(text_x, y - 0.42 * inch, company_address)

    contact_parts = []
    if company_phone:
        contact_parts.append(f"Ph: {company_phone}")
    if company_fax:
        contact_parts.append(f"Fax: {company_fax}")
    if contact_parts:
        c.drawString(text_x, y - 0.58 * inch, "  |  ".join(contact_parts))

    # Divider
    y -= logo_h + 0.18 * inch
    c.setStrokeColor(colors.HexColor("#2563EB"))
    c.setLineWidth(2)
    c.line(margin, y, w - margin, y)
    y -= 0.45 * inch

    # ── Title ───────────────────────────────────────────────────
    c.setFont("Helvetica-Bold", 20)
    c.setFillColor(colors.HexColor("#1E3A5F"))
    c.drawCentredString(w / 2, y, "FAX TRANSMISSION")
    y -= 0.55 * inch
    c.setFillColor(colors.black)

    # ── Info box ────────────────────────────────────────────────
    box_x = margin
    box_w = w - 2 * margin
    box_h = 1.65 * inch
    row_h = box_h / 3

    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.5)
    c.rect(box_x, y - box_h, box_w, box_h)

    # Row dividers
    c.line(box_x, y - row_h, box_x + box_w, y - row_h)
    c.line(box_x, y - row_h * 2, box_x + box_w, y - row_h * 2)

    # Column divider (middle)
    mid_x = box_x + box_w / 2
    c.line(mid_x, y, mid_x, y - box_h)

    rows = [
        ("TO:",   to_name or "",                        "DATE:",  datetime.now().strftime("%B %d, %Y")),
        ("FAX:",  to_fax or "",                         "PAGES:", f"{total_pages}  (incl. cover)"),
        ("FROM:", from_name or "",                      "RE:",    re or ""),
    ]

    pad = 0.12 * inch
    for i, (l1, v1, l2, v2) in enumerate(rows):
        row_y = y - (i + 0.62) * row_h
        c.setFont("Helvetica-Bold", 9)
        c.drawString(box_x + pad, row_y, l1)
        c.drawString(mid_x + pad, row_y, l2)
        c.setFont("Helvetica", 9)
        c.drawString(box_x + 0.9 * inch, row_y, _truncate(v1, 38))
        c.drawString(mid_x + 0.9 * inch, row_y, _truncate(v2, 38))

    y -= box_h + 0.45 * inch

    # ── Notes ───────────────────────────────────────────────────
    c.setFont("Helvetica-Bold", 10)
    c.setFillColor(colors.HexColor("#1E3A5F"))
    c.drawString(margin, y, "NOTES / MESSAGE:")
    y -= 0.08 * inch
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.5)
    c.line(margin, y, w - margin, y)
    y -= 0.28 * inch
    c.setFillColor(colors.black)

    if notes:
        c.setFont("Helvetica", 10)
        max_chars = 85
        lines: list[str] = []
        for para in notes.split("\n"):
            if not para:
                lines.append("")
                continue
            while len(para) > max_chars:
                # Break at last space within limit
                split_at = para.rfind(" ", 0, max_chars)
                if split_at == -1:
                    split_at = max_chars
                lines.append(para[:split_at])
                para = para[split_at:].lstrip()
            lines.append(para)

        for line in lines[:25]:
            if y < margin + 0.6 * inch:
                break
            c.drawString(margin, y, line)
            y -= 0.2 * inch

    # ── Footer ──────────────────────────────────────────────────
    footer_y = margin
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.5)
    c.line(margin, footer_y + 0.32 * inch, w - margin, footer_y + 0.32 * inch)
    c.setFont("Helvetica-Oblique", 7)
    c.setFillColor(colors.gray)
    c.drawCentredString(
        w / 2,
        footer_y + 0.12 * inch,
        "CONFIDENTIAL: This fax is intended solely for the named recipient. "
        "If received in error, please notify the sender immediately and destroy this transmission.",
    )

    c.save()
    logger.info("Cover page generated: %s", output_path)
    return output_path


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"
