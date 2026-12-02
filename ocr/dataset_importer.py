"""OCR training dataset importer.

Imports a structured training dataset ZIP produced by the FaxBridge dataset
generation tool.  Dataset ZIPs have this structure:

    manifest.json               — list of {id, split, category, image, ground_truth}
    README.txt                  — optional notes
    train/rx_001.tif
    train/rx_001.json           — ground truth annotation
    validation/rx_050.tif
    validation/rx_050.json
    test/rx_180.tif
    test/rx_180.json

This importer is SEPARATE from import_zip() in feedback.py which handles
flat correction ZIPs exported from pharmacist-corrected samples.

Storage:  %APPDATA%\\FaxBridge\\datasets\\<dataset_id>\\
  — Completely separate from training\\ (correction folder)
  — is_synthetic is ALWAYS True; these records NEVER enter WinRx
  — Only train/ split samples are used for rule learning
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

DATASETS_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge" / "datasets"
KNOWN_METADATA = {"manifest.json", "README.txt", "readme.txt", "README.md", "readme.md"}
VALID_SPLITS = {"train", "validation", "test"}


def datasets_dir() -> Path:
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    return DATASETS_DIR


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_dataset_path(name: str) -> bool:
    """Return True if the archive member name is safe to process."""
    p = Path(name)
    if p.is_absolute():
        return False
    if ".." in p.parts:
        return False
    if len(p.parts) > 2:
        return False
    return True


@dataclass
class DatasetSummary:
    dataset_id: str = ""
    total_manifest_entries: int = 0
    matched_pairs: int = 0
    imported_train: int = 0
    imported_validation: int = 0
    imported_test: int = 0
    skipped: int = 0
    invalid: int = 0
    ocr_method: str = "reference_text"
    details: list[str] = field(default_factory=list)

    @property
    def total_imported(self) -> int:
        return self.imported_train + self.imported_validation + self.imported_test


def _run_ocr_on_bytes(image_bytes: bytes, suffix: str = ".tif") -> tuple[str, str]:
    """Run RapidOCR on image bytes.  Returns (text, method).

    method is 'rapidocr' on success or 'unavailable' on any error.
    Never raises.
    """
    try:
        import tempfile
        from ocr.engine import extract_text
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(image_bytes)
            tmp_path = Path(tmp.name)
        try:
            text, method = extract_text(tmp_path)
            if method.startswith("error:"):
                return "", "unavailable"
            return text, "rapidocr"
        finally:
            try:
                tmp_path.unlink()
            except Exception:
                pass
    except Exception as e:
        logger.debug("OCR on image bytes failed: %s", e)
        return "", "unavailable"


def import_training_dataset(
    zip_path: str,
    dry_run: bool = False,
    run_ocr: bool = True,
) -> DatasetSummary:
    """Import a structured OCR training dataset ZIP.

    Args:
        zip_path: Path to the structured training ZIP.
        dry_run:  If True, analyse without writing (for preview / testing).
        run_ocr:  If True (default), run RapidOCR on each image to produce
                  raw_text from actual OCR output.  Falls back to
                  reference_text when OCR is unavailable.

    Returns DatasetSummary describing what was / would be done.

    Security:
        - All archive member paths validated (no traversal, no absolute).
        - Only entries in manifest.json are processed.
        - Entries without synthetic:true in ground truth are rejected.
        - Only train split samples feed adaptive rule learning.
    """
    summary = DatasetSummary()
    summary.dataset_id = str(uuid.uuid4())

    if not zipfile.is_zipfile(zip_path):
        summary.details.append("Not a valid ZIP file.")
        return summary

    with zipfile.ZipFile(zip_path, "r") as zf:
        all_names = set(zf.namelist())

        # ── 1. Load manifest ──────────────────────────────────────────────────
        if "manifest.json" not in all_names:
            summary.details.append("manifest.json not found in archive root.")
            summary.invalid += 1
            return summary

        try:
            manifest_bytes = zf.read("manifest.json")
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as e:
            summary.details.append(f"Could not parse manifest.json: {e}")
            summary.invalid += 1
            return summary

        if isinstance(manifest, list):
            entries = manifest
        elif isinstance(manifest, dict):
            entries = manifest.get("entries", [])
        else:
            summary.details.append("manifest.json has unexpected format (must be list or dict with 'entries').")
            summary.invalid += 1
            return summary

        summary.total_manifest_entries = len(entries)
        logger.info("Dataset manifest has %d entries", len(entries))

        # ── 2. Create dataset output directory ───────────────────────────────
        ds_dir = datasets_dir() / summary.dataset_id

        # ── 3. Process each manifest entry ───────────────────────────────────
        ocr_methods_used: set[str] = set()

        for entry in entries:
            if not isinstance(entry, dict):
                summary.invalid += 1
                summary.details.append(f"INVALID entry (not a dict): {entry!r}")
                continue

            entry_id   = entry.get("id", "")
            split      = entry.get("split", "").lower()
            image_path = entry.get("image", "")
            gt_path    = entry.get("ground_truth", "")

            if split not in VALID_SPLITS:
                summary.invalid += 1
                summary.details.append(f"INVALID {entry_id}: unknown split {split!r}")
                continue

            if not _safe_dataset_path(image_path) or not _safe_dataset_path(gt_path):
                summary.invalid += 1
                summary.details.append(
                    f"INVALID {entry_id}: unsafe path in image or ground_truth"
                )
                continue

            if image_path not in all_names:
                summary.invalid += 1
                summary.details.append(f"MISSING IMAGE {entry_id}: {image_path}")
                continue

            if gt_path not in all_names:
                summary.invalid += 1
                summary.details.append(f"MISSING GT {entry_id}: {gt_path}")
                continue

            # ── Load ground truth ─────────────────────────────────────────────
            try:
                gt = json.loads(zf.read(gt_path).decode("utf-8"))
            except Exception as e:
                summary.invalid += 1
                summary.details.append(f"INVALID GT {entry_id}: {e}")
                continue

            if not gt.get("synthetic", False):
                summary.invalid += 1
                summary.details.append(
                    f"REJECTED {entry_id}: synthetic flag not set — "
                    "refusing to import real patient data as training dataset"
                )
                continue

            # ── Get raw_text from OCR or reference_text ──────────────────────
            reference_text = gt.get("reference_text", "")
            raw_text = ""
            ocr_method = "reference_text"

            if run_ocr:
                image_bytes = zf.read(image_path)
                suffix = Path(image_path).suffix or ".tif"
                raw_text, ocr_method = _run_ocr_on_bytes(image_bytes, suffix=suffix)

            if not raw_text:
                raw_text = reference_text
                ocr_method = "reference_text"

            if not raw_text:
                summary.skipped += 1
                summary.details.append(f"SKIPPED {entry_id}: no text from OCR or reference_text")
                continue

            ocr_methods_used.add(ocr_method)

            # ── Build corrected_fields from ground truth ──────────────────────
            corrected_fields: dict[str, str] = {}
            gt_field_map = {
                "patient_surname": "patient_surname",
                "patient_given":   "patient_given",
                "patient_phn":     "patient_phn",
                "patient_dob":     "patient_dob",
                "drug_name":       "drug_name",
                "sig":             "sig",
                "qty":             "qty",
                "refills":         "refills",
                "rx_date":         "rx_date",
                "dr_name":         "dr_name",
                "dr_number":       "dr_number",
                "msp_number":      "msp_number",
            }
            for gt_key, cf_key in gt_field_map.items():
                val = gt.get(gt_key, "")
                if val:
                    corrected_fields[cf_key] = str(val)

            medications     = gt.get("medications", [])
            document_format = gt.get("format", "unknown")

            # ── Write sample ──────────────────────────────────────────────────
            summary.matched_pairs += 1
            if not dry_run:
                split_dir = ds_dir / split
                split_dir.mkdir(parents=True, exist_ok=True)

                sid          = str(uuid.uuid4())
                content_hash = _hash_text(raw_text)
                ts_prefix    = datetime.now(timezone.utc).isoformat()[:19].replace(":", "-")
                sample = {
                    "schema_version":    2,
                    "sample_id":         sid,
                    "timestamp":         _now_iso(),
                    "fax_filename":      Path(image_path).name,
                    "document_format":   document_format,
                    "content_hash":      content_hash,
                    "raw_text":          raw_text,
                    "corrected_fields":  corrected_fields,
                    "medications":       medications,
                    "is_synthetic":      True,
                    "correction_history": [],
                    "dataset_split":     split,
                    "dataset_id":        summary.dataset_id,
                    "ocr_method":        ocr_method,
                    "source_entry_id":   entry_id,
                }
                dest = split_dir / f"{ts_prefix}_{sid[:8]}.json"
                tmp  = dest.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8") as fout:
                    json.dump(sample, fout, indent=2, ensure_ascii=False)
                tmp.replace(dest)

                if split == "train":
                    try:
                        from ocr.llm_parser import update_rules
                        update_rules(sample)
                    except Exception as e:
                        logger.debug("Could not update adaptive rules for train sample: %s", e)

            if split == "train":
                summary.imported_train += 1
            elif split == "validation":
                summary.imported_validation += 1
            elif split == "test":
                summary.imported_test += 1

            summary.details.append(f"OK [{split}] {entry_id} (ocr={ocr_method})")

        # ── Write dataset metadata ────────────────────────────────────────────
        if not dry_run and summary.total_imported > 0:
            ds_dir.mkdir(parents=True, exist_ok=True)
            meta = {
                "dataset_id":         summary.dataset_id,
                "imported_at":        _now_iso(),
                "source_zip":         Path(zip_path).name,
                "total_entries":      summary.total_manifest_entries,
                "matched_pairs":      summary.matched_pairs,
                "imported_train":     summary.imported_train,
                "imported_validation": summary.imported_validation,
                "imported_test":      summary.imported_test,
                "ocr_method":         summary.ocr_method,
            }
            with open(ds_dir / "dataset_meta.json", "w") as mf:
                json.dump(meta, mf, indent=2)

    if len(ocr_methods_used) == 0:
        summary.ocr_method = "none"
    elif len(ocr_methods_used) == 1:
        summary.ocr_method = next(iter(ocr_methods_used))
    else:
        summary.ocr_method = "mixed"

    logger.info(
        "import_training_dataset %s dry_run=%s: "
        "total=%d matched=%d train=%d val=%d test=%d skip=%d invalid=%d method=%s",
        zip_path, dry_run,
        summary.total_manifest_entries, summary.matched_pairs,
        summary.imported_train, summary.imported_validation, summary.imported_test,
        summary.skipped, summary.invalid, summary.ocr_method,
    )
    return summary


def list_datasets() -> list[dict]:
    """Return summary rows for each imported training dataset."""
    dd = datasets_dir()
    rows = []
    for ds_dir in sorted(dd.iterdir()):
        meta_file = ds_dir / "dataset_meta.json"
        if meta_file.exists():
            try:
                with open(meta_file) as f:
                    meta = json.load(f)
                rows.append(meta)
            except Exception:
                pass
    return rows
