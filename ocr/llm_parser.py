"""Local template-based prescription field matcher.

PIPA-compliant: no data ever leaves the machine.

When a new fax arrives, its OCR text is compared against previously
saved pharmacist corrections (in %APPDATA%/FaxBridge/training/).
If the text is similar enough to a known fax template (same clinic,
same form layout), the saved corrected fields are used as a starting
point — the pharmacist still reviews and can change anything.

Similarity is measured by Jaccard overlap of lowercased word sets,
which is fast, dependency-free, and works well for structured forms
that reuse the same headers and labels each time.
"""
import logging

logger = logging.getLogger(__name__)

# Minimum word-overlap fraction to consider a training example a match.
# 0.55 means at least 55 % of unique words must appear in both texts.
SIMILARITY_THRESHOLD = 0.55


def _jaccard(a: str, b: str) -> float:
    ws_a = set(a.lower().split())
    ws_b = set(b.lower().split())
    if not ws_a or not ws_b:
        return 0.0
    return len(ws_a & ws_b) / len(ws_a | ws_b)


def match_from_training(text: str) -> dict:
    """Return corrected fields from the closest matching training example.

    Returns {} if no training data exists or no example meets the threshold.
    All computation is local — no network calls.
    """
    from ocr.feedback import load_examples
    examples = load_examples(n=50)   # compare against up to 50 recent corrections
    if not examples:
        return {}

    best_score = 0.0
    best_fields: dict = {}
    for ex in examples:
        score = _jaccard(text, ex.get("raw_text", ""))
        if score > best_score:
            best_score = score
            best_fields = ex.get("corrected_fields", {})

    if best_score >= SIMILARITY_THRESHOLD:
        logger.info("Local template match: score=%.2f — pre-filling from training", best_score)
        result = dict(best_fields)
        result["raw_text"] = text
        return result

    logger.debug("No training template matched (best=%.2f, threshold=%.2f)",
                 best_score, SIMILARITY_THRESHOLD)
    return {}
