"""Regression tests for the OCR training dataset importer.

Tests verify:
  - All 200 image+annotation pairs from the supplied ZIP are recognised
  - train/validation/test split counts match the ZIP manifest
  - Synthetic flag is always True on imported samples
  - Samples are stored separately from the correction folder
  - import_zip() (correction importer) silently skips non-JSON/metadata/subdir files

Run with:
    python3 -m pytest tests/test_dataset_importer.py -v
    python3 -m pytest tests/test_dataset_importer.py -v -k "not live"   # skip live ZIP tests
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

DATASET_ZIP = Path("/Users/taminderjitsingh/Downloads/faxbridge_new_training_200.zip")
HAS_DATASET = DATASET_ZIP.exists()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

class _TempDatasets:
    """Context manager that redirects DATASETS_DIR to a temp directory."""
    def __enter__(self):
        self.tmp = tempfile.mkdtemp()
        import ocr.dataset_importer as di
        self._orig = di.DATASETS_DIR
        di.DATASETS_DIR = Path(self.tmp) / "datasets"
        self.di = di
        return self

    def __exit__(self, *_):
        import ocr.dataset_importer as di
        di.DATASETS_DIR = self._orig
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


class _TempTraining:
    """Context manager that sets APPDATA to a temporary directory."""
    def __enter__(self):
        self.tmp = tempfile.mkdtemp()
        self.original_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.tmp
        import ocr.feedback as fb
        self.feedback = fb
        fb.TRAINING_DIR = Path(self.tmp) / "FaxBridge" / "training"
        return self

    def __exit__(self, *_):
        if self.original_appdata is not None:
            os.environ["APPDATA"] = self.original_appdata
        elif "APPDATA" in os.environ:
            del os.environ["APPDATA"]
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


def _make_correction_zip(tmp_dir: Path, samples: list[dict]) -> Path:
    """Build a flat correction ZIP for testing import_zip()."""
    zip_path = tmp_dir / "corrections.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for i, sample in enumerate(samples):
            zf.writestr(f"sample_{i:03d}.json", json.dumps(sample))
    return zip_path


def _make_dataset_zip(tmp_dir: Path, entries: list[dict], images: dict[str, bytes] | None = None) -> Path:
    """Build a minimal structured dataset ZIP for testing import_training_dataset()."""
    zip_path = tmp_dir / "dataset.zip"
    if images is None:
        images = {}
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(entries))
        zf.writestr("README.txt", "This is a training dataset.")
        for entry in entries:
            img_path = entry.get("image", "")
            gt_path  = entry.get("ground_truth", "")
            if img_path:
                zf.writestr(img_path, images.get(img_path, b"TIFF_PLACEHOLDER"))
            if gt_path:
                gt = {
                    "schema_version": 2,
                    "synthetic": True,
                    "format": entry.get("category", "generic"),
                    "category": entry.get("category", "generic"),
                    "patient_surname": "SYNTHETIC",
                    "drug_name": "METFORMIN 500 MG",
                    "reference_text": f"Patient: SYNTHETIC\nDrug: METFORMIN 500 MG\nQty: 90",
                    "medications": [{"drug_name": "METFORMIN 500 MG", "qty": "90"}],
                }
                zf.writestr(gt_path, json.dumps(gt))
    return zip_path


# ---------------------------------------------------------------------------
# TEST GROUP 1: import_zip() silently ignores dataset-ZIP content
# ---------------------------------------------------------------------------

class TestCorrectionImporterSkipsDatasetContent:
    """import_zip() must silently skip images, metadata, and subdirectory files."""

    def test_tif_files_silently_skipped(self):
        """TIF images must not count as invalid or skipped entries."""
        from ocr.feedback import import_zip

        with _TempTraining() as ctx:
            tmp = Path(ctx.tmp)
            zip_path = tmp / "mixed.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("train/rx_001.tif", b"TIFF_DATA")
                zf.writestr("train/rx_001.json", json.dumps({
                    "schema_version": 2, "synthetic": True,
                    "reference_text": "Patient: TEST",
                    "format": "generic",
                }))
            summary = import_zip(str(zip_path))
            assert summary.invalid == 0, (
                f"TIF file counted as invalid: {summary.details}"
            )

    def test_manifest_json_silently_skipped(self):
        """manifest.json must be ignored in import_zip(), not treated as a sample."""
        from ocr.feedback import import_zip

        with _TempTraining() as ctx:
            tmp = Path(ctx.tmp)
            zip_path = tmp / "with_manifest.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("manifest.json", json.dumps([{"id": "x"}]))
                zf.writestr("README.txt", "readme")
            summary = import_zip(str(zip_path))
            assert summary.invalid == 0
            assert summary.new_samples == 0

    def test_dataset_zip_via_correction_importer_gives_zero_samples(self):
        """Importing a full dataset ZIP via import_zip() returns 0 samples (not 400+ errors)."""
        from ocr.feedback import import_zip

        with _TempTraining() as ctx:
            tmp = Path(ctx.tmp)
            # Build a minimal dataset ZIP with 3 image+json pairs + manifest + README
            entries = [
                {"id": f"rx_{i:03d}", "split": "train",
                 "image": f"train/rx_{i:03d}.tif",
                 "ground_truth": f"train/rx_{i:03d}.json"}
                for i in range(3)
            ]
            zip_path = _make_dataset_zip(tmp, entries)
            summary = import_zip(str(zip_path))
            assert summary.invalid == 0, f"Should have 0 invalid, got {summary.invalid}: {summary.details}"
            assert summary.new_samples == 0
            assert summary.skipped == 0, f"Should have 0 skipped, got {summary.skipped}"


# ---------------------------------------------------------------------------
# TEST GROUP 2: dataset_importer — unit tests with synthetic ZIPs
# ---------------------------------------------------------------------------

class TestDatasetImporterUnit:
    def test_manifest_missing_returns_error(self):
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                zip_path = Path(td) / "no_manifest.zip"
                with zipfile.ZipFile(zip_path, "w") as zf:
                    zf.writestr("train/rx_001.tif", b"TIFF")
                summary = import_training_dataset(str(zip_path), dry_run=True, run_ocr=False)
                assert summary.total_manifest_entries == 0
                assert summary.invalid > 0

    def test_non_synthetic_entries_rejected(self):
        """Ground truth without synthetic:true must be refused."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = [{"id": "rx_001", "split": "train",
                            "image": "train/rx_001.tif",
                            "ground_truth": "train/rx_001.json"}]
                zip_path = td_path / "real_data.zip"
                with zipfile.ZipFile(zip_path, "w") as zf:
                    zf.writestr("manifest.json", json.dumps(entries))
                    zf.writestr("train/rx_001.tif", b"TIFF")
                    zf.writestr("train/rx_001.json", json.dumps({
                        "schema_version": 2,
                        "synthetic": False,  # real patient data — must be refused
                        "reference_text": "Patient: REAL",
                        "format": "generic",
                    }))
                summary = import_training_dataset(str(zip_path), dry_run=True, run_ocr=False)
                assert summary.matched_pairs == 0
                assert summary.invalid == 1

    def test_path_traversal_in_manifest_rejected(self):
        """Unsafe paths inside manifest entries must be rejected."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = [{"id": "evil", "split": "train",
                            "image": "../evil.tif",
                            "ground_truth": "train/rx_001.json"}]
                zip_path = td_path / "traversal.zip"
                with zipfile.ZipFile(zip_path, "w") as zf:
                    zf.writestr("manifest.json", json.dumps(entries))
                summary = import_training_dataset(str(zip_path), dry_run=True, run_ocr=False)
                assert summary.matched_pairs == 0
                assert summary.invalid > 0

    def test_split_counts_match_manifest(self):
        """imported_train / imported_validation / imported_test match the manifest splits."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = []
                for split, count in [("train", 5), ("validation", 2), ("test", 3)]:
                    for i in range(count):
                        entries.append({
                            "id": f"{split}_{i:03d}",
                            "split": split,
                            "image": f"{split}/rx_{i:03d}.tif",
                            "ground_truth": f"{split}/rx_{i:03d}.json",
                        })
                zip_path = _make_dataset_zip(td_path, entries)
                summary = import_training_dataset(str(zip_path), dry_run=True, run_ocr=False)
                assert summary.total_manifest_entries == 10
                assert summary.matched_pairs == 10
                assert summary.imported_train == 5
                assert summary.imported_validation == 2
                assert summary.imported_test == 3

    def test_dry_run_does_not_write_files(self):
        """dry_run=True must not write any files."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = [{"id": "rx_001", "split": "train",
                            "image": "train/rx_001.tif",
                            "ground_truth": "train/rx_001.json"}]
                zip_path = _make_dataset_zip(td_path, entries)
                before = list(ctx.di.DATASETS_DIR.rglob("*")) if ctx.di.DATASETS_DIR.exists() else []
                summary = import_training_dataset(str(zip_path), dry_run=True, run_ocr=False)
                after = list(ctx.di.DATASETS_DIR.rglob("*")) if ctx.di.DATASETS_DIR.exists() else []
                assert len(before) == len(after), "dry_run wrote files"
                assert summary.matched_pairs == 1

    def test_imported_samples_always_synthetic(self):
        """Every written sample must have is_synthetic=True."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = [{"id": f"rx_{i:03d}", "split": "train",
                            "image": f"train/rx_{i:03d}.tif",
                            "ground_truth": f"train/rx_{i:03d}.json"} for i in range(3)]
                zip_path = _make_dataset_zip(td_path, entries)
                import_training_dataset(str(zip_path), dry_run=False, run_ocr=False)
                for p in ctx.di.DATASETS_DIR.rglob("*.json"):
                    if p.name == "dataset_meta.json":
                        continue
                    with open(p) as f:
                        s = json.load(f)
                    assert s.get("is_synthetic") is True, (
                        f"Sample {p.name} missing is_synthetic=True"
                    )

    def test_dataset_stored_separately_from_corrections(self):
        """Dataset samples must not be written into the correction training folder."""
        from ocr.dataset_importer import import_training_dataset, DATASETS_DIR

        with _TempTraining() as tr_ctx, _TempDatasets() as ds_ctx:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                entries = [{"id": "rx_001", "split": "train",
                            "image": "train/rx_001.tif",
                            "ground_truth": "train/rx_001.json"}]
                zip_path = _make_dataset_zip(td_path, entries)
                import_training_dataset(str(zip_path), dry_run=False, run_ocr=False)

            correction_files = list(tr_ctx.feedback.training_dir().rglob("*.json"))
            assert len(correction_files) == 0, (
                "Dataset samples landed in the correction folder"
            )


# ---------------------------------------------------------------------------
# TEST GROUP 3: live tests against the actual 200-entry ZIP
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not HAS_DATASET, reason="Dataset ZIP not available locally")
class TestLiveDataset200:
    """These tests require faxbridge_new_training_200.zip in ~/Downloads."""

    def test_all_200_manifest_entries_found(self):
        """All 200 entries in the manifest have matching image+annotation pairs."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            summary = import_training_dataset(
                str(DATASET_ZIP), dry_run=True, run_ocr=False
            )
            assert summary.total_manifest_entries == 200, (
                f"Expected 200 manifest entries, got {summary.total_manifest_entries}"
            )
            assert summary.matched_pairs == 200, (
                f"Expected 200 matched pairs, got {summary.matched_pairs}\n"
                + "\n".join(l for l in summary.details if "MISSING" in l or "INVALID" in l)
            )
            assert summary.invalid == 0, (
                f"Expected 0 invalid, got {summary.invalid}\n"
                + "\n".join(l for l in summary.details if "INVALID" in l or "REJECTED" in l)
            )

    def test_split_counts_140_20_40(self):
        """Train=140, Validation=20, Test=40."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            summary = import_training_dataset(
                str(DATASET_ZIP), dry_run=True, run_ocr=False
            )
            assert summary.imported_train == 140, (
                f"Expected 140 train, got {summary.imported_train}"
            )
            assert summary.imported_validation == 20, (
                f"Expected 20 validation, got {summary.imported_validation}"
            )
            assert summary.imported_test == 40, (
                f"Expected 40 test, got {summary.imported_test}"
            )

    def test_all_200_imported_with_reference_text(self):
        """All 200 entries import successfully using reference_text (no OCR needed)."""
        from ocr.dataset_importer import import_training_dataset

        with _TempDatasets() as ctx:
            summary = import_training_dataset(
                str(DATASET_ZIP), dry_run=False, run_ocr=False
            )
            assert summary.total_imported == 200, (
                f"Expected 200 total imported, got {summary.total_imported}\n"
                + "\n".join(l for l in summary.details if "SKIPPED" in l or "INVALID" in l)
            )
            assert summary.ocr_method == "reference_text"

    def test_imported_files_stored_in_datasets_dir(self):
        """Files land under DATASETS_DIR, not in the correction training folder."""
        from ocr.dataset_importer import import_training_dataset

        with _TempTraining() as tr_ctx, _TempDatasets() as ds_ctx:
            import_training_dataset(str(DATASET_ZIP), dry_run=False, run_ocr=False)

            correction_files = list(tr_ctx.feedback.training_dir().rglob("*.json"))
            dataset_files    = list(ds_ctx.di.DATASETS_DIR.rglob("*.json"))

            assert len(correction_files) == 0, (
                f"Synthetic samples landed in correction folder: {len(correction_files)} files"
            )
            # 200 samples + 1 dataset_meta.json
            assert len(dataset_files) >= 200, (
                f"Expected ≥ 200 dataset files, got {len(dataset_files)}"
            )

    def test_correction_importer_handles_dataset_zip_gracefully(self):
        """import_zip() on a dataset ZIP must return 0 samples with 0 invalid entries."""
        from ocr.feedback import import_zip

        with _TempTraining() as ctx:
            summary = import_zip(str(DATASET_ZIP))
            assert summary.new_samples == 0, (
                f"import_zip() should import 0 from a dataset ZIP, got {summary.new_samples}"
            )
            assert summary.invalid == 0, (
                f"import_zip() should have 0 invalid from a dataset ZIP, got {summary.invalid}\n"
                + "\n".join(l for l in summary.details if "INVALID" in l)
            )
