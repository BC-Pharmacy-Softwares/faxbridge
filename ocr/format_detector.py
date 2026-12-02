"""Prescription format detector.

Identifies the document layout from stable structural features:
  'oscar'    — OSCAR EMR (labels: Health Ins.#, Requesting:, MSP -, Repeats:)
  'bimble'   — Bimble Pro (two-column layout, Licence #, DOB/Sex/Age block)
  'generic'  — Printed prescription with explicit field labels
  'unknown'  — Unrecognised format; conservative generic parser is used

New formats can be added by appending a FormatSignature entry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class FormatSignature:
    name: str
    required_patterns: list[str]   # all must match (re.search, IGNORECASE)
    optional_patterns: list[str] = field(default_factory=list)
    min_optional_matches: int = 0  # at least this many optionals must also match
    weight: int = 1                # higher weight breaks ties


_SIGNATURES: list[FormatSignature] = [
    FormatSignature(
        name="oscar",
        required_patterns=[
            r"health\s+ins\.?\s*#",           # PHN label
            r"(?:repeats?|refills?)\s*:",      # refill label
        ],
        optional_patterns=[
            r"requesting\s*:",                 # prescriber label
            r"MSP\s*[-#]",                     # MSP number
            r"Qty\s*:",                        # quantity label
        ],
        min_optional_matches=1,
        weight=3,
    ),
    FormatSignature(
        name="bimble",
        required_patterns=[
            r"licence\s*#",                    # prescriber licence block
            r"(?:DOB|date\s*of\s*birth)\s*[:/]?[^\n]{0,30}sex\s*[:/]?",  # DOB+Sex on same line
        ],
        optional_patterns=[
            r"drug\s+allerg",                  # allergies section
            r"total\s+quantity",
        ],
        min_optional_matches=0,
        weight=2,
    ),
    FormatSignature(
        name="generic",
        required_patterns=[
            r"(?:drug|medication|rx|med)\s*[:#]",
        ],
        optional_patterns=[
            r"(?:sig|directions?|instructions?)\s*[:#]",
            r"(?:refills?|repeats?)\s*[:#x]?\s*\d",
            r"(?:qty|quantity)\s*[:#]",
        ],
        min_optional_matches=1,
        weight=1,
    ),
]


def detect_format(text: str) -> str:
    """Return the most likely prescription format name."""
    best_name = "unknown"
    best_score = 0

    for sig in _SIGNATURES:
        # All required patterns must match
        if not all(re.search(p, text, re.IGNORECASE) for p in sig.required_patterns):
            continue
        # Count optional matches
        opt_matches = sum(
            1 for p in sig.optional_patterns if re.search(p, text, re.IGNORECASE)
        )
        if opt_matches < sig.min_optional_matches:
            continue
        score = sig.weight + opt_matches
        if score > best_score:
            best_score = score
            best_name = sig.name

    return best_name
