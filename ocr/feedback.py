"""Persistent OCR correction store — schema v2.

Each time a pharmacist corrects OCR fields and clicks "Save Correction",
a JSON file is written to the training folder.

Training folder: %APPDATA%\\FaxBridge\\training\\
  — lives in user AppData, NOT inside the app folder
  — survives app reinstalls, upgrades, and fresh system restores

Schema v2 changes from v1
--------------------------
- Unique UUID sample_id (instead of timestamp-based filename collisions)
- ISO-8601 UTC timestamps
- SHA-256 content hash of raw_text (enables duplicate-content detection)
- document_format field
- medications[] list
- correction_history list
- is_synthetic flag (prevents submission of test data to WinRx)
- schema_version field

Backward compatibility
----------------------
v1 files (no sample_id, no schema_version) are read transparently.
save_correction() always writes v2.

ZIP import safety
-----------------
import_zip() validates all archive member paths against path traversal
(no leading /, no .., no absolute paths) before extracting anything.

PRIVACY NOTE
------------
Training files contain patient PHI.  Access should be restricted to
authorised pharmacy staff.  The training folder should be:
  - Excluded from backups that leave the facility.
  - Included in facility-authorised encrypted backups.
  - Subject to the facility's PHI retention policy.
  - Deleted under the facility's secure deletion procedure.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
import zipfile
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

TRAINING_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge" / "training"
SCHEMA_VERSION = 2


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def training_dir() -> Path:
    TRAINING_DIR.mkdir(parents=True, exist_ok=True)
    return TRAINING_DIR


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_archive_name(name: str) -> bool:
    """Return True only if name is safe to extract (no path traversal).

    Allows files inside one level of subdirectory (e.g. train/rx_001.json,
    test/rx_050.json, validation/rx_010.json) as training dataset ZIPs
    commonly use this layout.  Rejects absolute paths, '..' components,
    and paths deeper than 2 levels.
    """
    p = Path(name)
    if p.is_absolute():
        return False
    if ".." in p.parts:
        return False
    if len(p.parts) > 2:
        return False
    return True


def _migrate_v1(data: dict) -> dict:
    """Upgrade a v1 training record to v2 in memory (does not write to disk)."""
    if data.get("schema_version", 1) >= SCHEMA_VERSION:
        return data
    data = dict(data)
    if "sample_id" not in data:
        data["sample_id"] = str(uuid.uuid4())
    if "content_hash" not in data:
        data["content_hash"] = _hash_text(data.get("raw_text", ""))
    # Normalise timestamp — v1 used local time without TZ
    if "timestamp" in data and "T" in data["timestamp"] and "+" not in data["timestamp"] and "Z" not in data["timestamp"]:
        data["timestamp"] = data["timestamp"] + "+00:00"
    data.setdefault("document_format", "unknown")
    data.setdefault("medications", [])
    data.setdefault("is_synthetic", False)
    data.setdefault("correction_history", [])
    data["schema_version"] = SCHEMA_VERSION
    return data


# ---------------------------------------------------------------------------
# Public write API
# ---------------------------------------------------------------------------

def save_correction(raw_text: str, corrected_fields: dict,
                    fax_filename: str = "",
                    document_format: str = "unknown",
                    medications: Optional[list] = None,
                    is_synthetic: bool = False,
                    sample_id: Optional[str] = None) -> Path:
    """Write one training sample (v2 schema) to the training folder.

    Returns the path of the saved file.  Uses atomic write (write to .tmp
    then rename) to prevent partial writes.

    SAFETY: raw_text is saved as-is; corrected_fields must come from the
    current document only — never from a previous training sample.
    """
    td = training_dir()
    sid = sample_id or str(uuid.uuid4())
    ts  = _now_iso()
    content_hash = _hash_text(raw_text)

    sample = {
        "schema_version":    SCHEMA_VERSION,
        "sample_id":         sid,
        "timestamp":         ts,
        "fax_filename":      fax_filename,
        "document_format":   document_format,
        "content_hash":      content_hash,
        "raw_text":          raw_text,
        "corrected_fields":  corrected_fields,
        "medications":       medications or [],
        "is_synthetic":      is_synthetic,
        "correction_history": [],
    }

    filename = f"{ts[:19].replace(':', '-')}_{sid[:8]}.json"
    dest = td / filename
    tmp  = dest.with_suffix(".tmp")

    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sample, f, indent=2, ensure_ascii=False)
    tmp.replace(dest)
    logger.info("Saved OCR correction: %s (format=%s synthetic=%s)",
                dest.name, document_format, is_synthetic)

    # Notify the adaptive rule engine about this new correction
    try:
        from ocr.llm_parser import update_rules
        update_rules(sample)
    except Exception as e:
        logger.debug("Could not update adaptive rules: %s", e)

    return dest


# ---------------------------------------------------------------------------
# Public read API
# ---------------------------------------------------------------------------

def load_examples(n: int = 50) -> list[dict]:
    """Return up to the most recent *n* correction samples, oldest first.

    Applies v1→v2 migration in memory.  Returns dicts with at minimum:
    sample_id, raw_text, corrected_fields, is_synthetic.
    """
    td = training_dir()
    files = sorted(td.glob("*.json"), key=lambda p: p.name)
    recent = files[-n:] if len(files) > n else files
    examples = []
    for p in recent:
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            data = _migrate_v1(data)
            if "raw_text" in data and "corrected_fields" in data:
                examples.append(data)
        except Exception as e:
            logger.warning("Could not load training sample %s: %s", p.name, e)
    return examples


def count() -> int:
    """Return the number of saved training samples."""
    try:
        return len(list(training_dir().glob("*.json")))
    except Exception:
        return 0


def list_samples(include_synthetic: bool = True) -> list[dict]:
    """Return summary rows for the training management UI."""
    rows = []
    td = training_dir()
    for p in sorted(td.glob("*.json"), key=lambda x: x.name, reverse=True):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            data = _migrate_v1(data)
            if not include_synthetic and data.get("is_synthetic"):
                continue
            rows.append({
                "file":           p.name,
                "sample_id":      data.get("sample_id", ""),
                "timestamp":      data.get("timestamp", ""),
                "fax_filename":   data.get("fax_filename", ""),
                "document_format": data.get("document_format", "unknown"),
                "is_synthetic":   data.get("is_synthetic", False),
                "patient_surname": data.get("corrected_fields", {}).get("patient_surname", ""),
                "drug_name":      data.get("corrected_fields", {}).get("drug_name", ""),
            })
        except Exception as e:
            logger.warning("Could not read sample %s: %s", p.name, e)
    return rows


def delete_sample(sample_id: str) -> bool:
    """Delete the training sample with the given sample_id.  Returns True if deleted."""
    td = training_dir()
    for p in td.glob("*.json"):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("sample_id") == sample_id:
                p.unlink()
                logger.info("Deleted training sample: %s (id=%s)", p.name, sample_id)
                return True
        except Exception:
            pass
    return False


# ---------------------------------------------------------------------------
# Import / Export
# ---------------------------------------------------------------------------

def export_zip(dest_path: str) -> int:
    """Zip all training samples into dest_path.  Returns sample count."""
    td = training_dir()
    files = list(td.glob("*.json"))
    with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, f.name)
    logger.info("Exported %d training samples to %s", len(files), dest_path)
    return len(files)


@dataclass
class ImportSummary:
    new_samples:    int = 0
    updated_samples: int = 0
    identical_duplicates: int = 0
    conflicting:    int = 0
    invalid:        int = 0
    skipped:        int = 0
    details:        list[str] = field(default_factory=list)


def import_zip(src_path: str,
               mode: str = "new_only",
               dry_run: bool = False) -> ImportSummary:
    """Import training samples from a ZIP archive.

    Args:
        src_path: Path to the ZIP file.
        mode:     'new_only'   — import only new sample IDs (default).
                  'replace'    — replace existing samples with the archive copy.
                  'merge'      — import new and replace only if archive is newer.
        dry_run:  If True, analyse without writing (for preview).

    Returns ImportSummary describing what was / would be done.

    ZIP safety: rejects any archive member with a path that contains '..',
    is absolute, or is not a plain .json filename.
    """
    summary = ImportSummary()
    td = training_dir()

    # Build index of existing samples by sample_id and by content_hash
    existing_by_id: dict[str, Path] = {}
    existing_by_hash: dict[str, Path] = {}
    for p in td.glob("*.json"):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            sid = d.get("sample_id")
            if sid:
                existing_by_id[sid] = p
            ch = d.get("content_hash") or _hash_text(d.get("raw_text", ""))
            if ch:
                existing_by_hash[ch] = p
        except Exception:
            pass

    if not zipfile.is_zipfile(src_path):
        summary.details.append("Not a valid ZIP file.")
        return summary

    with zipfile.ZipFile(src_path, "r") as zf:
        for name in zf.namelist():
            # Skip directory entries
            if name.endswith("/"):
                continue

            # Safety check
            if not _safe_archive_name(name):
                summary.skipped += 1
                summary.details.append(f"SKIPPED (unsafe path): {name}")
                continue

            # Silently skip non-JSON files (images, metadata files, etc.)
            if Path(name).suffix.lower() != ".json":
                continue

            # Silently skip known metadata files (belong to dataset ZIPs)
            if Path(name).name in ("manifest.json", "README.txt", "readme.txt",
                                   "README.md", "readme.md"):
                continue

            # Silently skip subdirectory files (those belong in dataset_importer)
            if len(Path(name).parts) > 1:
                continue

            # Parse the JSON
            try:
                raw_bytes = zf.read(name)
                incoming = json.loads(raw_bytes.decode("utf-8"))
                incoming = _migrate_v1(incoming)
            except Exception as e:
                summary.invalid += 1
                summary.details.append(f"INVALID {name}: {e}")
                continue

            # Validate required fields
            if not incoming.get("raw_text") or not incoming.get("corrected_fields"):
                summary.invalid += 1
                summary.details.append(f"INVALID {name}: missing raw_text or corrected_fields")
                continue

            sid = incoming.get("sample_id", "")
            ch  = incoming.get("content_hash") or _hash_text(incoming.get("raw_text", ""))

            # Identical content already exists?
            if ch in existing_by_hash and existing_by_hash[ch].exists():
                summary.identical_duplicates += 1
                summary.details.append(f"DUPLICATE (same content): {name}")
                continue

            # Sample ID conflict?
            if sid in existing_by_id:
                if mode == "new_only":
                    summary.skipped += 1
                    summary.details.append(f"SKIPPED (id exists, new_only): {name}")
                    continue
                elif mode == "replace":
                    if not dry_run:
                        dest = td / name
                        tmp  = dest.with_suffix(".tmp")
                        with open(tmp, "wb") as fout:
                            fout.write(raw_bytes if isinstance(raw_bytes, bytes)
                                       else raw_bytes.encode())
                        tmp.replace(dest)
                    summary.updated_samples += 1
                    summary.details.append(f"REPLACED: {name}")
                    continue
                elif mode == "merge":
                    # Compare timestamps
                    existing_ts  = ""
                    incoming_ts  = incoming.get("timestamp", "")
                    try:
                        with open(existing_by_id[sid], encoding="utf-8") as ef:
                            existing_ts = json.load(ef).get("timestamp", "")
                    except Exception:
                        pass
                    if incoming_ts > existing_ts:
                        if not dry_run:
                            dest = td / name
                            tmp  = dest.with_suffix(".tmp")
                            with open(tmp, "w", encoding="utf-8") as fout:
                                json.dump(incoming, fout, indent=2, ensure_ascii=False)
                            tmp.replace(dest)
                        summary.updated_samples += 1
                        summary.details.append(f"MERGED (newer): {name}")
                    else:
                        summary.skipped += 1
                        summary.details.append(f"SKIPPED (not newer): {name}")
                    continue

            # New sample
            if not dry_run:
                dest = td / name
                # Avoid overwriting an existing filename with a different sample_id
                if dest.exists():
                    dest = td / f"{name[:-5]}_{sid[:8]}.json"
                tmp = dest.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8") as fout:
                    json.dump(incoming, fout, indent=2, ensure_ascii=False)
                tmp.replace(dest)
            summary.new_samples += 1
            summary.details.append(f"NEW: {name}")

    logger.info(
        "import_zip %s mode=%s dry_run=%s: new=%d updated=%d dup=%d invalid=%d skipped=%d",
        src_path, mode, dry_run,
        summary.new_samples, summary.updated_samples,
        summary.identical_duplicates, summary.invalid, summary.skipped,
    )
    return summary
