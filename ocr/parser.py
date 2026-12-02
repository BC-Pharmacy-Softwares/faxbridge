"""Prescription field extraction pipeline.

Routing:
  parse_prescription(text) → format detection → specialist parser → result dict

All values are extracted from the *current* document only.
No value from a previous training sample is ever prefilled here.

Field status codes
------------------
Every field in the returned dict can have a companion ``<field>_status`` key:
  'extracted'   — found with reasonable confidence
  'uncertain'   — found but low confidence or ambiguous
  'missing'     — no evidence in the document; left blank intentionally
  'conflicting' — multiple candidate values found; human review required
"""
from __future__ import annotations

import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_prescription(text: str, config=None) -> dict:
    """Extract prescription fields from OCR text.

    1. Try adaptive structural rules from saved corrections (safe — no value
       copying from previous records).
    2. Detect prescription format (OSCAR, Bimble Pro, Generic/Unknown).
    3. Delegate to the appropriate specialist parser.
    4. Fall back to the generic regex parser.

    Returns a dict with at minimum: raw_text, patient_surname, patient_given,
    patient_phn, drug_name, qty, qty_unit, qty_original, sig, refills,
    dr_name, dr_number, msp_number, dr_college, rx_date, note, medications[].
    """
    fields: dict = {"raw_text": text}

    # --- Specialist parsers -------------------------------------------------
    try:
        from ocr.format_detector import detect_format
        fmt = detect_format(text)
    except Exception:
        fmt = "generic"

    fields["document_format"] = fmt

    try:
        if fmt == "oscar":
            from ocr.parsers.oscar import parse as oscar_parse
            specialist = oscar_parse(text)
        elif fmt == "bimble":
            from ocr.parsers.bimble import parse as bimble_parse
            specialist = bimble_parse(text)
        else:
            specialist = None
    except Exception as e:
        logger.warning("Specialist parser failed (%s): %s — falling back to generic", fmt, e)
        specialist = None

    if specialist:
        fields.update(specialist)
        fields.setdefault("raw_text", text)
        return fields

    # --- Generic parser -----------------------------------------------------
    generic = _regex_parse(text)
    fields.update(generic)
    return fields


# ---------------------------------------------------------------------------
# Generic regex parser (safe, no cross-patient data)
# ---------------------------------------------------------------------------

def _search(patterns: list[str], text: str, flags: int = re.IGNORECASE) -> str:
    """Return the first capture group from the first matching pattern, or ''."""
    for pat in patterns:
        m = re.search(pat, text, flags)
        if m:
            try:
                return m.group(1).strip()
            except IndexError:
                return m.group(0).strip()
    return ""


def _regex_parse(text: str) -> dict:
    """Conservative regex extraction — leaves fields blank when uncertain.

    Fixed bugs vs previous version:
      - DOB is NOT used as a fallback for PHN (PHN and DOB are distinct).
      - rx_date requires an explicit date label; not grabbed from arbitrary text.
      - SIG is preserved in full (including leading Take/Apply/Use/Inhale).
      - MSP number is extracted separately from college licence number.
      - Quantity expression preserved as-is; units kept separate.
      - Zero refills ('Repeats: 0') distinguished from missing refill info.
    """
    fields: dict = {"raw_text": text}

    # ── Patient ───────────────────────────────────────────────────────────────
    # Try explicit "Patient: Last, First" or "Name: Last, First"
    m = re.search(
        r"(?:patient|pt\.?|name)\s*[:#]\s*([A-Za-z'\-]+),\s*([A-Za-z'\-]+)",
        text, re.IGNORECASE,
    )
    if m:
        fields["patient_surname"] = m.group(1).strip()
        fields["patient_given"]   = m.group(2).strip()
    else:
        # Try uppercase "SURNAME, GIVEN" on its own line (common on OSCAR faxes)
        m2 = re.search(r"^([A-Z][A-Z'\-]{1,30}),\s+([A-Z][A-Za-z'\-]+)", text, re.MULTILINE)
        if m2:
            fields["patient_surname"] = m2.group(1).strip()
            fields["patient_given"]   = m2.group(2).strip()
        else:
            fields["patient_surname"] = ""
            fields["patient_given"]   = ""

    # PHN — only from PHN-labelled fields; NEVER from DOB
    fields["patient_phn"] = _search([
        r"(?:PHN|health\s*(?:ins\.?|insurance|number)|provincial\s*health(?:\s*number)?|phn\s*#?)\s*[:#]?\s*([0-9]{7,12})",
        r"(?:health\s*card|hcn)\s*[:#]?\s*([0-9]{7,12})",
    ], text)

    # ── Drug / Medication ─────────────────────────────────────────────────────
    fields["drug_name"] = _search([
        r"(?:drug|medication|rx|med)\s*[:#]\s*([A-Za-z0-9 \-\/\.\+]+(?:mg|mcg|mL|g|%|units?|IU)?)",
        r"(?:dispense|disp)\s*[:#]\s*([A-Za-z0-9 \-\/\.\+]+(?:mg|mcg|mL|g|%|units?|IU)?)",
    ], text)

    # Quantity — preserve the original expression (e.g. "2 wks", "30 tabs", "100 mL")
    qty_raw = _search([
        r"(?:qty|quantity|dispense\s*qty|disp)\s*[:#]?\s*([0-9][^\n]{0,30})",
        r"#\s*([0-9][^\n]{0,20})",
    ], text)
    fields["qty_original"] = qty_raw

    # Try to split numeric quantity from unit
    qty_num = ""
    qty_unit = ""
    if qty_raw:
        m_qty = re.match(r"(\d+(?:\.\d+)?)\s*([A-Za-z%][A-Za-z\s]{0,20})?", qty_raw)
        if m_qty:
            qty_num  = m_qty.group(1) or ""
            qty_unit = (m_qty.group(2) or "").strip()
    fields["qty"]      = qty_num
    fields["qty_unit"] = qty_unit

    # SIG — preserve complete directions including leading word
    fields["sig"] = _search([
        r"(?:sig|directions?|instructions?)\s*[:#]\s*(.+?)(?:\n(?:qty|quantity|refill|repeat|#\s*\d)|$)",
        r"(?:^|\n)((?:take|use|apply|inhale|insert|place|instil)\s+.+?)(?:\n(?:qty|quantity|refill|repeat|#\s*\d)|$)",
    ], text, re.IGNORECASE | re.DOTALL)

    # Refills — distinguish explicit '0' from missing
    m_refills = re.search(
        r"(?:refills?|repeats?)\s*[:#x]?\s*(\d+)",
        text, re.IGNORECASE,
    )
    if m_refills:
        fields["refills"] = m_refills.group(1).strip()
        fields["refills_explicit"] = True
    else:
        fields["refills"] = ""
        fields["refills_explicit"] = False

    # ── Prescriber ────────────────────────────────────────────────────────────
    fields["dr_name"] = _search([
        r"(?:requesting|prescriber|physician)\s*[:#]\s*(?:Dr\.?\s*)?([A-Za-z][A-Za-z\s\.\-']{1,60})(?:\n|,|MSP|licence|lic|CPSBC|$)",
        r"(?:dr\.?|doctor)\s*[:#]\s*([A-Za-z\s\.]{3,60})(?:\n|,|M\.?D\.?|$)",
        r"(?:signed\s*by|signature)\s*[:#]\s*([A-Za-z\s\.]{3,60})(?:\n|,|M\.?D\.?|$)",
    ], text)

    # MSP number — BC-specific 5-digit prescriber identifier
    fields["msp_number"] = _search([
        r"(?:MSP\s*[-#:]?\s*|MSP\s+#\s*)([0-9]{4,8})",
    ], text)

    # College licence number — separate from MSP
    fields["dr_college"] = ""
    fields["dr_number"] = _search([
        r"(?:CPSBC|CPSO|CPSM|CPSNS|CPSS|CPSSK|CPSA|CPSP|CPSPEI|CPSNB)\s*#?\s*[:#]?\s*([0-9A-Z]{4,10})",
        r"(?:college\s*(?:licence|lic)\.?|lic\.?)\s*[:#]?\s*([0-9]{4,10})",
    ], text)

    m_college = re.search(
        r"\b(CPSO|CPSBC|CPSM|CPSNS|CPSS|CPSSK|CPSA|CPSP|CPSPEI|CPSNB)\b",
        text, re.IGNORECASE,
    )
    if m_college:
        fields["dr_college"] = m_college.group(1).upper()

    # ── Date — requires an explicit label; never grab an arbitrary date ───────
    fields["rx_date"] = _search([
        r"(?:rx\s*date|date\s*written|date\s*prescribed|prescription\s*date)\s*[:#]?\s*(\d{4}[-/]\d{2}[-/]\d{2})",
        r"(?:rx\s*date|date\s*written|date\s*prescribed|prescription\s*date)\s*[:#]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        r"(?:^|\n)date\s*[:#]?\s*(\d{4}[-/]\d{2}[-/]\d{2})",
        r"(?:^|\n)date\s*[:#]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
    ], text)

    # ── Notes / clinical notes (do not store OCR diagnostics here) ───────────
    fields["note"] = ""

    # ── Medications list (single-medication fallback) ─────────────────────────
    if fields.get("drug_name"):
        fields["medications"] = [{
            "drug_name":     fields["drug_name"],
            "strength":      "",
            "dosage_form":   "",
            "sig":           fields.get("sig", ""),
            "qty_original":  fields.get("qty_original", ""),
            "qty":           fields.get("qty", ""),
            "qty_unit":      fields.get("qty_unit", ""),
            "refills":       fields.get("refills", ""),
            "refills_explicit": fields.get("refills_explicit", False),
            "source_text":   "",
        }]
    else:
        fields["medications"] = []

    return fields
