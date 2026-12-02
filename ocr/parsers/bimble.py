"""Bimble Pro prescription parser.

Bimble Pro faxes use a two-column layout:

  Left column:                 Right column:
  - Clinic info                - Patient name + PHN
  - Pharmacy info              - DOB / Sex / Age
  - Prescriber certification   - Drug allergies
                               - Rx date
                               - Medication blocks
                               - SIG
                               - Total quantity
                               - Refills
                               - Prescriber sig / licence

Key extraction rules
--------------------
- Patient information is in the RIGHT column; clinic and pharmacy names are
  in the LEFT column.  We use spatial reasoning from the OCR layout text to
  separate them (left column text generally appears before right column text
  in reading order if columns were interleaved; we use column-position heuristic).
- PHN appears inline with patient demographics as a digit string following
  "PHN:" or as a bare digit string in the demographics block.
- Medication names are uppercase.
- Quantities may include parenthetical units, e.g. "30 (Thirty)".
- Licence # is on the prescriber block (right column, near signature area).
"""
from __future__ import annotations

import re
from typing import Optional


def _strip_clinic_pharmacy_lines(text: str) -> str:
    """Heuristically remove lines that belong to the clinic/pharmacy left column.

    Strategy: lines with common clinic/pharmacy keywords at the start are
    likely left-column content.  Remove them so they don't pollute patient fields.
    """
    clinic_keywords = re.compile(
        r"^\s*(?:clinic|pharmacy|pharmac|dispensary|medical|centre|center|"
        r"tel|fax|phone|ph\s*:|address|suite|street|ave|blvd|dr\s*\.|"
        r"certified|certification|prescriber\s+certification)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    lines = text.split("\n")
    cleaned = [l for l in lines if not clinic_keywords.match(l)]
    return "\n".join(cleaned)


def _parse_qty_expression(raw: str) -> dict:
    """Parse quantity possibly written as '30 (Thirty)' or '100 mL'."""
    raw = raw.strip()
    result = {
        "qty_original": raw,
        "qty_type": "unknown",
        "qty": "",
        "qty_unit": "",
        "duration_value": None,
        "duration_unit": None,
    }
    if not raw:
        return result
    # Remove parenthetical word representations: "30 (Thirty)" → "30"
    cleaned = re.sub(r"\s*\([A-Za-z\s]+\)", "", raw).strip()
    m = re.match(r"(\d+(?:\.\d+)?)\s*([A-Za-z%][A-Za-z\s]{0,20})?", cleaned)
    if m:
        result["qty_type"] = "numeric"
        result["qty"] = m.group(1)
        result["qty_unit"] = (m.group(2) or "").strip()
    return result


def parse(text: str) -> dict:
    """Parse a Bimble Pro prescription."""
    fields: dict = {"raw_text": text, "document_format": "bimble"}

    # Remove clinic/pharmacy lines to avoid cross-assignment
    cleaned = _strip_clinic_pharmacy_lines(text)

    # ── Patient name ─────────────────────────────────────────────────────────
    # Often appears as "SURNAME, GIVEN" near "PHN:" line
    m_name = re.search(
        r"^([A-Z][A-Z'\-]{1,30}),\s+([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+)?)",
        cleaned, re.MULTILINE,
    )
    if not m_name:
        m_name = re.search(
            r"(?:patient|name)\s*[:#]\s*([A-Za-z'\-]+),\s*([A-Za-z'\-]+)",
            cleaned, re.IGNORECASE,
        )
    if m_name:
        fields["patient_surname"] = m_name.group(1).strip()
        fields["patient_given"]   = m_name.group(2).strip()
    else:
        fields["patient_surname"] = ""
        fields["patient_given"]   = ""

    # ── PHN ───────────────────────────────────────────────────────────────────
    m_phn = re.search(
        r"(?:PHN|personal\s*health\s*number|health\s*number)\s*[:#]?\s*([0-9]{7,12})",
        cleaned, re.IGNORECASE,
    )
    fields["patient_phn"] = m_phn.group(1).strip() if m_phn else ""

    # ── DOB (informational only — NOT used as PHN fallback) ───────────────────
    m_dob = re.search(
        r"(?:DOB|date\s*of\s*birth)\s*[:#]?\s*(\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        cleaned, re.IGNORECASE,
    )
    fields["patient_dob"] = m_dob.group(1).strip() if m_dob else ""

    # ── Drug allergies ────────────────────────────────────────────────────────
    m_allergy = re.search(
        r"(?:drug\s*allerg[^:\n]*)[:\s]+([^\n]+)",
        cleaned, re.IGNORECASE,
    )
    fields["drug_allergies"] = m_allergy.group(1).strip() if m_allergy else ""

    # ── Prescription date ─────────────────────────────────────────────────────
    m_date = re.search(
        r"(?:rx\s*date|date\s*written|date\s*prescribed|prescription\s*date)\s*[:#]?\s*"
        r"(\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        cleaned, re.IGNORECASE,
    )
    fields["rx_date"] = m_date.group(1).strip() if m_date else ""

    # ── Medications ───────────────────────────────────────────────────────────
    # Bimble: uppercase drug name, then SIG, then Total quantity, then Refills
    medications = []
    drug_pat = re.compile(
        r"^([A-Z][A-Z0-9\-\.\/\+\s]{2,60}"
        r"(?:MG|MCG|ML|G|%|IU|TABLET|CAPSULE|CAP|TAB|CREAM|OINTMENT|SOLUTION|"
        r"SUSPENSION|PATCH|SPRAY|DROPS?|INHALER|MDI|DPI|INJECTION|INJ|LIQUID|SYRUP)[^\n]*)$",
        re.MULTILINE,
    )
    for m_drug in drug_pat.finditer(cleaned):
        drug_line = m_drug.group(1).strip()
        after = cleaned[m_drug.end():]
        lines_after = [l.strip() for l in after.split("\n") if l.strip()]

        sig = ""
        qty_raw = ""
        refills = ""
        refills_explicit = False

        idx = 0
        # SIG line (not a quantity or refill line)
        if idx < len(lines_after) and not re.match(
                r"(?:qty|quantity|total\s*qty|total\s*quantity|refills?|repeats?)\s*[:#]",
                lines_after[idx], re.I):
            sig = lines_after[idx]
            idx += 1

        for extra in lines_after[idx:idx + 4]:
            m_qty = re.search(
                r"(?:total\s*qty|total\s*quantity|qty|quantity)\s*[:#]?\s*([^\n]+)",
                extra, re.I,
            )
            if m_qty:
                qty_raw = m_qty.group(1).strip()
            m_ref = re.search(r"(?:refills?|repeats?)\s*[:#x]?\s*(\d+)", extra, re.I)
            if m_ref:
                refills = m_ref.group(1).strip()
                refills_explicit = True

        qty_info = _parse_qty_expression(qty_raw)
        medications.append({
            "drug_name": drug_line,
            "strength":  "",
            "dosage_form": "",
            "sig":       sig,
            **qty_info,
            "refills":   refills,
            "refills_explicit": refills_explicit,
            "source_text": drug_line,
        })

    # ── Prescriber ────────────────────────────────────────────────────────────
    m_dr = re.search(
        r"(?:dr\.?|physician|prescriber)\s*[:#]?\s*([A-Za-z][A-Za-z\s\.\-']{1,60})"
        r"(?:\n|,|licence|lic|CPSBC|$)",
        cleaned, re.IGNORECASE,
    )
    fields["dr_name"] = m_dr.group(1).strip() if m_dr else ""

    m_lic = re.search(
        r"licence\s*#\s*[:#]?\s*([0-9]{4,10})",
        cleaned, re.IGNORECASE,
    )
    fields["dr_number"] = m_lic.group(1).strip() if m_lic else ""
    fields["msp_number"] = ""

    # Promote first medication to top-level
    if medications:
        first = medications[0]
        fields["drug_name"]     = first["drug_name"]
        fields["sig"]           = first["sig"]
        fields["qty_original"]  = first["qty_original"]
        fields["qty"]           = first["qty"]
        fields["qty_unit"]      = first["qty_unit"]
        fields["refills"]       = first["refills"]
        fields["refills_explicit"] = first["refills_explicit"]
        fields["medications"]   = medications
    else:
        fields["drug_name"]     = ""
        fields["sig"]           = ""
        fields["qty_original"]  = ""
        fields["qty"]           = ""
        fields["qty_unit"]      = ""
        fields["refills"]       = ""
        fields["refills_explicit"] = False
        fields["medications"]   = []

    fields["note"] = ""
    return fields
