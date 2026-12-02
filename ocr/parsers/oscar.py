"""OSCAR EMR prescription parser.

Handles the OSCAR family fax format which typically includes:
  - Unlabelled patient name in SURNAME, GIVEN format near the top
  - Health Ins.# for the BC PHN
  - Requesting: for the prescriber name
  - MSP - NNNNN for the prescriber MSP number
  - Repeats: N for refills
  - Qty: <expression> for the quantity (may be a duration, e.g. "2 wks")

Quantity handling
-----------------
OSCAR often uses a duration-based quantity such as "Qty:2 wks" meaning
"dispense enough for 2 weeks" rather than "dispense 2 tablets".

  Input:   APO-NAPROXEN 500 MG TABLET / BID PRN / Qty:2 wks Repeats:0
  Output:
    medication:    APO-NAPROXEN 500 MG TABLET
    sig:           BID PRN
    qty_original:  2 wks
    qty_type:      duration
    duration_value: 2
    duration_unit:  weeks
    qty:           null  (never infer "2 tablets" from a duration)
    refills:       0
    refills_explicit: True
"""
from __future__ import annotations

import re
from typing import Optional

# Maps of duration abbreviations to canonical unit names
_DURATION_UNITS: dict[str, str] = {
    "d": "days",   "day": "days",   "days": "days",
    "w": "weeks",  "wk": "weeks",   "wks": "weeks",  "week": "weeks",  "weeks": "weeks",
    "m": "months", "mo": "months",  "mos": "months", "month": "months", "months": "months",
}


def _parse_qty_expression(raw: str) -> dict:
    """Parse a raw quantity string into structured fields.

    Returns a dict with:
      qty_original, qty_type ('numeric'|'duration'|'unknown'),
      qty (numeric dispensing quantity or '' for duration),
      qty_unit, duration_value, duration_unit.
    """
    raw = raw.strip()
    result: dict = {
        "qty_original":  raw,
        "qty_type":      "unknown",
        "qty":           "",
        "qty_unit":      "",
        "duration_value": None,
        "duration_unit":  None,
    }

    if not raw:
        return result

    # Duration: "2 wks", "14 days", "1 month"
    m_dur = re.match(
        r"(\d+(?:\.\d+)?)\s*(" + "|".join(re.escape(k) for k in _DURATION_UNITS) + r")\b",
        raw, re.IGNORECASE,
    )
    if m_dur:
        unit_key = m_dur.group(2).lower()
        result["qty_type"]      = "duration"
        result["duration_value"] = m_dur.group(1)
        result["duration_unit"]  = _DURATION_UNITS[unit_key]
        result["qty"]           = ""  # never infer tablet count from a duration
        result["qty_unit"]      = ""
        return result

    # Numeric: "30 tabs", "100 mL", "2.5 g"
    m_num = re.match(r"(\d+(?:\.\d+)?)\s*([A-Za-z%][A-Za-z\s]{0,20})?", raw)
    if m_num:
        result["qty_type"] = "numeric"
        result["qty"]      = m_num.group(1)
        result["qty_unit"] = (m_num.group(2) or "").strip()

    return result


def _extract_medications(text: str) -> list[dict]:
    """Extract one or more medication blocks from OSCAR OCR text.

    OSCAR typically formats each medication as:
      DRUG_NAME STRENGTH FORM
      SIG
      Qty:<expression> Repeats:<n>

    Returns a list of medication dicts.
    """
    medications = []

    # Heuristic: uppercase line followed by SIG line, then Qty/Repeats line
    # Pattern: at least two uppercase words (drug name), possibly with numbers
    drug_line_pat = re.compile(
        r"^([A-Z][A-Z0-9\-\.\/\+\s]{2,60}(?:MG|MCG|ML|G|%|IU|TABLET|CAPSULE|CAP|TAB|"
        r"CREAM|OINTMENT|SOLUTION|SUSPENSION|PATCH|SPRAY|DROPS?|INHALER|MDI|DPI|"
        r"INJECTION|INJ|LIQUID|ELIXIR|SYRUP)[^\n]*)$",
        re.MULTILINE,
    )

    for m_drug in drug_line_pat.finditer(text):
        drug_line = m_drug.group(1).strip()
        after = text[m_drug.end():]

        # Next non-empty line is the SIG
        sig = ""
        qty_raw = ""
        refills = ""
        refills_explicit = False

        lines_after = [l.strip() for l in after.split("\n") if l.strip()]

        # First non-empty line after drug: SIG (if it doesn't look like a Qty line)
        idx = 0
        if idx < len(lines_after) and not re.match(r"Qty\s*:", lines_after[idx], re.I):
            sig = lines_after[idx]
            idx += 1

        # Next line(s): look for Qty: and Repeats:
        for extra_line in lines_after[idx:idx + 3]:
            m_qty = re.search(r"Qty\s*:\s*([^\s\n]+(?:\s+[^\s\n]+)?)", extra_line, re.I)
            if m_qty:
                qty_raw = m_qty.group(1).strip()
            m_rep = re.search(r"Repeats?\s*:\s*(\d+)", extra_line, re.I)
            if m_rep:
                refills = m_rep.group(1).strip()
                refills_explicit = True
            if m_qty or m_rep:
                break

        qty_info = _parse_qty_expression(qty_raw)

        medications.append({
            "drug_name":       drug_line,
            "strength":        "",  # embedded in drug_name for OSCAR
            "dosage_form":     "",
            "sig":             sig,
            **qty_info,
            "refills":         refills,
            "refills_explicit": refills_explicit,
            "source_text":     drug_line,
        })

    return medications


def parse(text: str) -> dict:
    """Parse an OSCAR EMR prescription."""
    fields: dict = {"raw_text": text, "document_format": "oscar"}

    # ── Patient name (usually first non-header line: SURNAME, GIVEN MIDDLE) ──
    m_name = re.search(
        r"^([A-Z][A-Z'\-]{1,30}),\s+([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+)?)",
        text, re.MULTILINE,
    )
    if m_name:
        fields["patient_surname"] = m_name.group(1).strip()
        fields["patient_given"]   = m_name.group(2).strip()
    else:
        fields["patient_surname"] = ""
        fields["patient_given"]   = ""

    # ── PHN — only from "Health Ins.#" label ─────────────────────────────────
    m_phn = re.search(
        r"health\s+ins\.?\s*#\s*[:\s]?\s*([0-9]{7,12})",
        text, re.IGNORECASE,
    )
    fields["patient_phn"] = m_phn.group(1).strip() if m_phn else ""

    # ── Prescriber name (Requesting: ...) ─────────────────────────────────────
    m_dr = re.search(
        r"requesting\s*:\s*(?:Dr\.?\s*)?([A-Za-z][A-Za-z\s\.\-']{1,60})(?:\n|MSP|$)",
        text, re.IGNORECASE,
    )
    fields["dr_name"] = m_dr.group(1).strip() if m_dr else ""

    # ── MSP number (MSP - NNNNN) ──────────────────────────────────────────────
    m_msp = re.search(r"MSP\s*[-#:]?\s*([0-9]{4,8})", text, re.IGNORECASE)
    fields["msp_number"] = m_msp.group(1).strip() if m_msp else ""

    # ── College licence ───────────────────────────────────────────────────────
    m_lic = re.search(
        r"(?:CPSBC|CPSO|CPSM|college\s*lic\.?)\s*#?\s*[:#]?\s*([0-9]{4,10})",
        text, re.IGNORECASE,
    )
    fields["dr_number"] = m_lic.group(1).strip() if m_lic else ""

    # ── Prescription date ─────────────────────────────────────────────────────
    m_date = re.search(
        r"(?:rx\s*date|date\s*written|date\s*prescribed|prescription\s*date)\s*[:#]?\s*"
        r"(\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        text, re.IGNORECASE,
    )
    fields["rx_date"] = m_date.group(1).strip() if m_date else ""

    # ── Medications ───────────────────────────────────────────────────────────
    medications = _extract_medications(text)

    if not medications:
        # Fallback: treat the whole text as a single unknown drug block
        fields["drug_name"]    = ""
        fields["sig"]          = ""
        fields["qty_original"] = ""
        fields["qty"]          = ""
        fields["qty_unit"]     = ""
        fields["refills"]      = ""
        fields["refills_explicit"] = False
        fields["medications"]  = []
    else:
        # Promote first medication fields to top-level for WinRx compatibility
        first = medications[0]
        fields["drug_name"]    = first["drug_name"]
        fields["sig"]          = first["sig"]
        fields["qty_original"] = first["qty_original"]
        fields["qty"]          = first["qty"]
        fields["qty_unit"]     = first["qty_unit"]
        fields["refills"]      = first["refills"]
        fields["refills_explicit"] = first["refills_explicit"]
        fields["medications"]  = medications

    fields["note"] = ""
    return fields
