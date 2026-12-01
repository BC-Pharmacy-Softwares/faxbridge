"""Parse prescription fields from raw OCR text of a faxed prescription.

Primary path:  Claude API (llm_parser) when an API key is configured.
Fallback path: regex heuristics (always available, no network required).

Returns a dict with best-effort extracted fields; all values may be empty
strings — the reviewer dialog lets the pharmacist correct them before submit.
"""
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)


def _search(patterns: list[str], text: str, flags: int = re.IGNORECASE) -> str:
    for pat in patterns:
        m = re.search(pat, text, flags)
        if m:
            return m.group(1).strip()
    return ""


def parse_prescription(text: str, config=None) -> dict:
    """Extract prescription fields from OCR text.

    If ``config`` has a ``claude_api_key``, the Claude API is tried first.
    Falls back to the regex parser automatically on any failure.
    """
    if config is not None:
        api_key = getattr(config, "claude_api_key", "")
        model   = getattr(config, "claude_model", "claude-haiku-5-5")
        if api_key:
            try:
                from ocr.llm_parser import parse_prescription_llm
                from ocr.feedback import load_examples
                examples = load_examples(limit=5)
                fields = parse_prescription_llm(
                    text, api_key=api_key, examples=examples, model=model
                )
                if fields:
                    logger.debug("LLM parser succeeded; model=%s", model)
                    return fields
                logger.debug("LLM parser returned empty; falling back to regex")
            except Exception as e:
                logger.warning("LLM parser error (%s); falling back to regex", e)

    return _regex_parse(text)


def _regex_parse(text: str) -> dict:
    """Extract prescription fields from OCR text.

    Returns keys: patient_surname, patient_given, patient_phn,
                  drug_name, qty, sig, refills,
                  dr_name, dr_number, dr_college, rx_date, raw_text.
    """
    fields: dict[str, str] = {"raw_text": text}

    # ── Patient ───────────────────────────────────────────────────────────────
    fields["patient_surname"] = _search([
        r"(?:patient|name)[:\s]+([A-Z][a-z]+),\s*([A-Z][a-z]+)",  # Last, First
        r"(?:patient|name)[:\s]+([A-Z][a-z]+)",
        r"^([A-Z][A-Z]+),\s+[A-Z]",
    ], text)

    # Try "Last, First" pattern — capture last name separately
    m = re.search(
        r"(?:patient|pt\.?|name)[:\s]+([A-Za-z'\-]+),\s*([A-Za-z'\-]+)",
        text, re.IGNORECASE,
    )
    if m:
        fields["patient_surname"] = m.group(1).strip()
        fields["patient_given"]   = m.group(2).strip()
    else:
        fields["patient_given"] = ""

    fields["patient_phn"] = _search([
        r"(?:PHN|health\s*number|provincial\s*health|phn\s*#)[:\s#]*([0-9]{7,12})",
        r"(?:DOB|date\s*of\s*birth)[:\s]+(\d{4}[-/]\d{2}[-/]\d{2})",
    ], text)

    # ── Drug ──────────────────────────────────────────────────────────────────
    fields["drug_name"] = _search([
        r"(?:drug|medication|rx|med)[:\s]+([A-Za-z0-9 \-\/\.]+(?:mg|mcg|mL|g|%|units)?)",
        r"(?:dispense|disp)[:\s]+([A-Za-z0-9 \-\/\.]+(?:mg|mcg|mL|g|%|units)?)",
    ], text)

    fields["qty"] = _search([
        r"(?:qty|quantity|dispense\s*qty|disp)[:\s#]*(\d+(?:\.\d+)?)\s*(?:tabs?|caps?|mL|g|units?)?",
        r"#\s*(\d+)\s*(?:tabs?|caps?|mL)",
    ], text)

    fields["sig"] = _search([
        r"(?:sig|directions?|instructions?)[:\s]+(.+?)(?:\n|refill|$)",
        r"(?:take|use|apply|inhale)\s+(.+?)(?:\n|refill|$)",
    ], text)

    fields["refills"] = _search([
        r"(?:refills?|repeats?)[:\s#]*(\d+)",
        r"(?:refills?|repeats?)\s*x\s*(\d+)",
    ], text)

    # ── Prescriber ────────────────────────────────────────────────────────────
    fields["dr_name"] = _search([
        r"(?:dr\.?|doctor|physician|prescriber)[:\s]+([A-Za-z\s\.]+?)(?:\n|,|licence|lic|#)",
        r"(?:signed|signature)[:\s]+([A-Za-z\s\.]+?)(?:\n|,|M\.?D\.?|$)",
    ], text)

    fields["dr_number"] = _search([
        r"(?:licence|lic\.?|cpso|cpsbc|cpsm|cpsns|cpss|college\s*#)[:\s#]*([0-9A-Z]{4,10})",
        r"(?:provider|prov|reg)[:\s#]*([0-9]{4,10})",
        r"(?:npi|dea)[:\s#]*([0-9A-Z]{7,10})",
    ], text)

    m_college = re.search(
        r"\b(CPSO|CPSBC|CPSM|CPSNS|CPSS|CPSSK|CPSA|CPSP|CPSPEI|CPSNB)\b",
        text, re.IGNORECASE,
    )
    fields["dr_college"] = m_college.group(1).upper() if m_college else ""

    # ── Date ──────────────────────────────────────────────────────────────────
    fields["rx_date"] = _search([
        r"(?:date|rx\s*date|written)[:\s]+(\d{4}[-/]\d{2}[-/]\d{2})",
        r"(?:date|rx\s*date|written)[:\s]+(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        r"(\d{4}-\d{2}-\d{2})",
    ], text)

    return fields
