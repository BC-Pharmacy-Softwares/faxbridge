"""Claude API-based prescription field extraction.

Uses the Anthropic SDK (pip install anthropic) to extract structured
prescription fields from raw OCR text.  Falls back gracefully when the
SDK is not installed or no API key is configured.
"""
import json
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a prescription parser for a Canadian pharmacy system.
Extract prescription fields from OCR text of faxed prescriptions.
Return a JSON object with EXACTLY these keys (empty string "" when not found):

{
  "patient_surname":  "",   // patient last/family name
  "patient_given":    "",   // patient first/given name
  "patient_phn":      "",   // Provincial Health Number (digits only, no spaces/dashes)
  "drug_name":        "",   // drug name + strength + form, e.g. "Metformin 500mg tablets"
  "qty":              "",   // numeric quantity only, e.g. "30"
  "sig":              "",   // directions, e.g. "Take 1 tablet twice daily with food"
  "refills":          "0",  // number of refills/repeats allowed, default "0"
  "dr_name":          "",   // prescriber full name
  "dr_number":        "",   // prescriber license / registration number
  "dr_college":       "",   // regulatory college abbreviation: CPSO, CPSBC, CPSM, etc.
  "rx_date":          ""    // prescription date, YYYY-MM-DD if possible
}

Rules:
- Include drug strength and form (tablets/capsules/mL) in drug_name when present.
- PHN: digits only, strip spaces, dashes, brackets.
- For rx_date, convert "Jan 5 2025" or "05/01/25" to ISO format YYYY-MM-DD.
- Return ONLY the JSON object — no explanation, no markdown, no code fences.
"""


def _has_anthropic() -> bool:
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def parse_prescription_llm(
    text: str,
    api_key: str,
    examples: Optional[list] = None,
    model: str = "claude-haiku-5-5",
) -> dict:
    """Extract prescription fields via Claude API.

    Returns a dict of fields (same keys as regex parser), or {} on failure.
    ``examples`` is an optional list of dicts with keys 'ocr_text' and
    'corrected_fields', used as few-shot examples to improve accuracy.
    """
    if not api_key:
        logger.debug("No Claude API key configured; skipping LLM parsing")
        return {}

    if not _has_anthropic():
        logger.warning("anthropic SDK not installed; LLM parsing unavailable")
        return {}

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)

    messages: list[dict] = []

    # Inject up to 3 recent pharmacist-corrected examples as few-shot pairs
    if examples:
        for ex in examples[-3:]:
            ocr = ex.get("ocr_text", "")
            corrected = ex.get("corrected_fields", {})
            if ocr and corrected:
                # Strip internal fields before showing to model
                display = {k: v for k, v in corrected.items()
                           if k not in ("raw_text", "note", "fax_source")}
                messages.append({"role": "user",
                                  "content": f"OCR Text:\n{ocr}"})
                messages.append({"role": "assistant",
                                  "content": json.dumps(display, ensure_ascii=False)})

    messages.append({"role": "user", "content": f"OCR Text:\n{text}"})

    try:
        response = client.messages.create(
            model=model,
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            messages=messages,
        )
    except anthropic.AuthenticationError:
        logger.error("Claude API: invalid API key")
        return {}
    except anthropic.RateLimitError:
        logger.warning("Claude API: rate limited; falling back to regex parser")
        return {}
    except Exception as e:
        logger.error("Claude API error: %s", e)
        return {}

    raw_content = ""
    for block in response.content:
        if block.type == "text":
            raw_content = block.text
            break

    # Parse the JSON the model returned
    fields = _extract_json(raw_content)
    if fields:
        fields["raw_text"] = text
    return fields


def _extract_json(text: str) -> dict:
    """Try to parse a JSON object from the model's response."""
    text = text.strip()
    # Strip markdown code fences if present
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Last-ditch: find the first {...} block
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {}
