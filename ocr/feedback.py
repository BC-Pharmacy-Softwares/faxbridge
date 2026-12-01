"""Persistent OCR correction store.

Each time a pharmacist corrects OCR fields and clicks "Save Correction",
a JSON file is written to the training folder. These files are loaded as
few-shot examples for the LLM parser on the next run.

Training folder: %APPDATA%/FaxBridge/training/
  — lives in user AppData, NOT inside the app folder
  — survives app reinstalls, upgrades, and fresh system restores
  — copy / zip this folder to migrate to a new machine
"""
import json
import logging
import os
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

TRAINING_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge" / "training"


def training_dir() -> Path:
    TRAINING_DIR.mkdir(parents=True, exist_ok=True)
    return TRAINING_DIR


def save_correction(raw_text: str, corrected_fields: dict, fax_filename: str = "") -> Path:
    """Write one training sample to the persistent training folder.

    Returns the path of the saved file.
    """
    td = training_dir()
    ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    sample = {
        "timestamp":        ts,
        "fax_filename":     fax_filename,
        "raw_text":         raw_text,
        "corrected_fields": corrected_fields,
    }
    path = td / f"{ts}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sample, f, indent=2, ensure_ascii=False)
    logger.info("Saved OCR correction: %s", path.name)
    return path


def load_examples(n: int = 5) -> list[dict]:
    """Return the most recent *n* correction samples, oldest first (for prompt order).

    Each item: {"raw_text": str, "corrected_fields": dict}
    """
    td = training_dir()
    files = sorted(td.glob("*.json"), key=lambda p: p.name)
    recent = files[-n:] if len(files) > n else files
    examples = []
    for p in recent:
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            if "raw_text" in data and "corrected_fields" in data:
                examples.append({
                    "raw_text":         data["raw_text"],
                    "corrected_fields": data["corrected_fields"],
                })
        except Exception as e:
            logger.warning("Could not load training sample %s: %s", p.name, e)
    return examples


def count() -> int:
    """Return the number of saved training samples."""
    try:
        return len(list(training_dir().glob("*.json")))
    except Exception:
        return 0


def export_zip(dest_path: str) -> int:
    """Zip all training samples into dest_path. Returns sample count."""
    import zipfile
    td = training_dir()
    files = list(td.glob("*.json"))
    with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, f.name)
    logger.info("Exported %d training samples to %s", len(files), dest_path)
    return len(files)


def import_zip(src_path: str) -> int:
    """Extract training samples from a zip into the training folder.

    Skips files that already exist (no overwrite — merge only).
    Returns the number of newly imported samples.
    """
    import zipfile
    td = training_dir()
    imported = 0
    with zipfile.ZipFile(src_path, "r") as zf:
        for name in zf.namelist():
            if not name.endswith(".json"):
                continue
            dest = td / name
            if dest.exists():
                continue   # already have it
            zf.extract(name, td)
            imported += 1
    logger.info("Imported %d new training samples from %s", imported, src_path)
    return imported
