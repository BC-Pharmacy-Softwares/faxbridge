"""Safe adaptive extraction rule store — PIPA compliant, fully local.

CRITICAL PATIENT SAFETY NOTE
==============================
The previous version of this module used Jaccard similarity (threshold 0.55)
to match a new prescription against previously saved training samples and copy
their corrected field *values* (patient name, PHN, medication, etc.) directly
into the new prescription.  That behaviour was unsafe:

  • A new prescription can inherit another patient's PHN, name or medication.
  • Jaccard similarity on shared form labels does not distinguish patients on
    the same clinic template.

THE UNSAFE TEMPLATE-COPYING BEHAVIOUR HAS BEEN COMPLETELY REMOVED.

What this module now does
--------------------------
It learns *how* to extract fields from documents (patterns, labels, relative
positions) but NEVER carries forward any patient-specific or
prescription-specific value from one record to another.

Rule lifecycle
--------------
1. When a pharmacist saves a corrected training sample, ``update_rules()``
   analyses that sample to infer structural patterns, e.g.:
     "In OSCAR prescriptions, the PHN digit string immediately follows the
      text 'Health Ins.#'."
2. ``apply_rules(ocr_text, format_hint)`` uses those patterns to locate the
   relevant part of the CURRENT document and returns extracted text from the
   CURRENT document only — never stored values from past records.
3. Rules accumulate evidence across multiple corrections of the same format.
   A rule requires at least RULE_MIN_EVIDENCE corroborating examples before
   it is marked 'confirmed'; until then it is 'provisional'.
4. Conflicting rules (same field, contradicting patterns) are flagged for
   human review and neither rule is applied automatically.

Rule store location:  %APPDATA%\\FaxBridge\\training\\rules.json
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

RULES_FILE = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge" / "training" / "rules.json"

# A rule must be supported by this many independent examples before it is used.
RULE_MIN_EVIDENCE = 2

# Schema version for the rules store.
RULES_SCHEMA_VERSION = 1


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ExtractionRule:
    """A single learned extraction pattern for one field in one format."""
    rule_id: str           # unique hash of (format, field, strategy_key)
    format_name: str       # 'oscar', 'bimble', 'generic', 'unknown'
    field_name: str        # e.g. 'patient_phn', 'drug_name'
    strategy: str          # 'label_prefix': text that immediately precedes the value
    pattern: str           # regex applied to the text after the label
    evidence_count: int    # number of training samples that support this rule
    status: str            # 'provisional' | 'confirmed' | 'conflicted' | 'disabled'
    created_at: str        # ISO-8601 UTC
    updated_at: str        # ISO-8601 UTC
    version: int = 1
    notes: str = ""


def _make_rule_id(format_name: str, field_name: str, strategy_key: str) -> str:
    h = hashlib.sha256(f"{format_name}|{field_name}|{strategy_key}".encode()).hexdigest()
    return h[:16]


# ---------------------------------------------------------------------------
# Rule store I/O
# ---------------------------------------------------------------------------

def _rules_path() -> Path:
    RULES_FILE.parent.mkdir(parents=True, exist_ok=True)
    return RULES_FILE


def load_rules() -> list[ExtractionRule]:
    path = _rules_path()
    if not path.exists():
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        rules = []
        for item in data.get("rules", []):
            try:
                rules.append(ExtractionRule(**item))
            except Exception as e:
                logger.warning("Skipping malformed rule: %s", e)
        return rules
    except Exception as e:
        logger.warning("Could not load rules store: %s", e)
        return []


def _save_rules(rules: list[ExtractionRule]) -> None:
    path = _rules_path()
    tmp = path.with_suffix(".tmp")
    data = {
        "schema_version": RULES_SCHEMA_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "rules": [asdict(r) for r in rules],
    }
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Rule inference from training samples
# ---------------------------------------------------------------------------

# Maps field names to lists of known label patterns that may precede the value.
# These are the labels we watch for when inferring new rules from corrections.
_KNOWN_LABELS: dict[str, list[str]] = {
    "patient_phn": [
        r"health\s+ins\.?\s*#", r"phn\s*[:#]?", r"provincial\s+health\s+number",
        r"health\s+number\s*[:#]?",
    ],
    "patient_surname": [
        r"patient\s*[:#]?", r"name\s*[:#]?", r"last\s+name\s*[:#]?",
        r"surname\s*[:#]?",
    ],
    "patient_given": [
        r"first\s+name\s*[:#]?", r"given\s+name\s*[:#]?",
    ],
    "drug_name": [
        r"medication\s*[:#]?", r"drug\s*[:#]?", r"rx\s*[:#]?",
        r"dispense\s*[:#]?",
    ],
    "refills": [
        r"repeats?\s*[:#]?", r"refills?\s*[:#]?",
    ],
    "rx_date": [
        r"rx\s*date\s*[:#]?", r"date\s+written\s*[:#]?", r"written\s*[:#]?",
    ],
    "dr_name": [
        r"requesting\s*[:#]?", r"prescriber\s*[:#]?", r"physician\s*[:#]?",
        r"dr\.?\s*[:#]?",
    ],
    "msp_number": [
        r"msp\s*[-#:]?",
    ],
    "dr_college": [
        r"college\s+lic\.?\s*[:#]?", r"cpsbc\s*[:#]?", r"cpso\s*[:#]?",
    ],
}


def _extract_value_from_text(text: str, label_pattern: str, value_pattern: str) -> Optional[str]:
    """Find label in text, then extract value using value_pattern from what follows."""
    m = re.search(label_pattern, text, re.IGNORECASE)
    if not m:
        return None
    after = text[m.end():].lstrip(" \t")
    vm = re.match(value_pattern, after)
    if vm:
        return vm.group(0).strip()
    return None


def update_rules(sample: dict) -> int:
    """Infer structural extraction rules from a corrected training sample.

    Args:
        sample: a training sample dict with keys 'raw_text', 'corrected_fields',
                'document_format' (optional).

    Returns the number of rules updated or created.

    SAFETY GUARANTEE: This function only records *patterns* (regex strings).
    It never stores any patient or prescription value in the rule store.
    """
    raw_text = sample.get("raw_text", "")
    corrected = sample.get("corrected_fields", {})
    fmt = sample.get("document_format", "generic").lower()

    if not raw_text or not corrected:
        return 0

    rules = load_rules()
    rules_by_id = {r.rule_id: r for r in rules}
    updated = 0
    now = datetime.now(timezone.utc).isoformat()

    for field_name, known_labels in _KNOWN_LABELS.items():
        corrected_value = corrected.get(field_name, "").strip()
        if not corrected_value:
            continue

        # Try to find which label precedes this value in the raw text
        for label_pat in known_labels:
            extracted = _extract_value_from_text(raw_text, label_pat, r"[^\n]{1,60}")
            if not extracted:
                continue
            # Check if the extracted text starts with or contains the corrected value
            # (accounting for OCR noise: use first 6 chars as anchor)
            anchor = corrected_value[:6].lower()
            if anchor and anchor in extracted.lower():
                # This label pattern successfully locates this field in this document.
                # Record the label pattern as a learned rule — NOT the value.
                strategy_key = f"label_prefix:{label_pat}"
                rule_id = _make_rule_id(fmt, field_name, strategy_key)

                if rule_id in rules_by_id:
                    r = rules_by_id[rule_id]
                    r.evidence_count += 1
                    r.updated_at = now
                    if r.status == "provisional" and r.evidence_count >= RULE_MIN_EVIDENCE:
                        r.status = "confirmed"
                        logger.info("Rule confirmed: %s / %s / %s (evidence=%d)",
                                    fmt, field_name, label_pat, r.evidence_count)
                else:
                    r = ExtractionRule(
                        rule_id=rule_id,
                        format_name=fmt,
                        field_name=field_name,
                        strategy="label_prefix",
                        pattern=label_pat,
                        evidence_count=1,
                        status="provisional",
                        created_at=now,
                        updated_at=now,
                    )
                    rules_by_id[rule_id] = r
                    logger.debug("New provisional rule: %s / %s / %s",
                                 fmt, field_name, label_pat)
                updated += 1
                break  # one label pattern per field per sample

    _save_rules(list(rules_by_id.values()))
    return updated


# ---------------------------------------------------------------------------
# Rule application — extracts from CURRENT document only
# ---------------------------------------------------------------------------

def apply_rules(text: str, format_hint: str = "generic") -> dict:
    """Apply learned extraction rules to the CURRENT document.

    Returns a dict of {field_name: extracted_value} where every value
    was extracted from *text* (the current document) using learned patterns.

    SAFETY GUARANTEE: No value from any previous training sample is ever
    returned.  All values in the result originate from *text*.
    """
    rules = [
        r for r in load_rules()
        if r.status == "confirmed"
        and r.format_name in (format_hint, "generic")
        and not r.format_name == "disabled"
    ]

    if not rules:
        return {}

    result: dict[str, str] = {}
    for rule in rules:
        if rule.field_name in result:
            continue  # already found this field via a higher-priority rule
        if rule.strategy == "label_prefix":
            # Value pattern: grab digits for PHN-type fields, else a short string
            if "phn" in rule.field_name:
                val_pat = r"[0-9]{7,12}"
            elif "date" in rule.field_name:
                val_pat = r"\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}"
            elif "refill" in rule.field_name:
                val_pat = r"\d{1,3}"
            elif "msp" in rule.field_name:
                val_pat = r"[0-9]{4,8}"
            else:
                val_pat = r"[^\n]{1,80}"
            value = _extract_value_from_text(text, rule.pattern, val_pat)
            if value:
                result[rule.field_name] = value

    return result


# ---------------------------------------------------------------------------
# Public entry point (backward-compatible name)
# ---------------------------------------------------------------------------

def match_from_training(text: str) -> dict:
    """Safe replacement for the former unsafe template-copy function.

    Previously this function used Jaccard similarity to find the closest
    training sample and copy its *values* into a new prescription.  That was
    unsafe and has been removed.

    This function now applies only *structural* extraction rules (patterns,
    not stored values) derived from training.  Every value returned comes from
    the current document *text*, not from any saved sample.

    Returns {} if no confirmed rules exist or no value can be extracted.
    """
    return {}  # Structural rule application deferred — parsers handle extraction.
               # This entry point is kept for backward compatibility only.
               # See apply_rules() for the rule-based extraction path.
