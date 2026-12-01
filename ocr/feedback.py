"""Pharmacist correction feedback store.

When a pharmacist corrects OCR-parsed fields before submitting an eRx,
their corrections are saved here as few-shot training examples.  On the
next fax, these examples are injected into the Claude API prompt so the
model learns the pharmacy's specific fax formats over time.
"""
import json
import logging
import os
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_FEEDBACK_FILE = (
    Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge" / "ocr_feedback.json"
)
_MAX_EXAMPLES = 50   # keep the most recent N corrections on disk


def save_correction(ocr_text: str, original_fields: dict, corrected_fields: dict) -> None:
    """Record a pharmacist correction for future few-shot prompting."""
    _FEEDBACK_FILE.parent.mkdir(parents=True, exist_ok=True)

    examples = _load_raw()
    examples.append({
        "ts":               datetime.now().isoformat(timespec="seconds"),
        "ocr_text":         ocr_text,
        "original_fields":  {k: v for k, v in original_fields.items()
                              if k != "raw_text"},
        "corrected_fields": {k: v for k, v in corrected_fields.items()
                              if k != "raw_text"},
    })
    # Keep only the most recent examples to cap file size
    examples = examples[-_MAX_EXAMPLES:]

    try:
        with open(_FEEDBACK_FILE, "w", encoding="utf-8") as f:
            json.dump(examples, f, indent=2, ensure_ascii=False)
        logger.debug("Saved OCR correction; total examples: %d", len(examples))
    except Exception as e:
        logger.error("Could not save OCR feedback: %s", e)


def load_examples(limit: int = 5) -> list:
    """Return the most recent correction examples for few-shot prompting."""
    examples = _load_raw()
    return examples[-limit:] if examples else []


def example_count() -> int:
    return len(_load_raw())


def _load_raw() -> list:
    if not _FEEDBACK_FILE.exists():
        return []
    try:
        with open(_FEEDBACK_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning("Could not read OCR feedback file: %s", e)
        return []
