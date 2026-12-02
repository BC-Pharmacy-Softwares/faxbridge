"""Critical patient safety regression tests.

The most important invariant tested here:
  A new prescription can NEVER inherit patient-specific or prescription-specific
  values from an unrelated training record.

Run with: python -m pytest tests/test_safety.py -v
"""
from __future__ import annotations

import json
import sys
import os
import tempfile
import uuid
from pathlib import Path

import pytest

# Allow importing from project root
sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

OSCAR_PATIENT_A = """SMITH, JOHN
Health Ins.# 9001234567
APO-NAPROXEN 500 MG TABLET
BID PRN
Qty:2 wks Repeats:0
Requesting: Dr. Alice Chen
MSP - 12345
"""

OSCAR_PATIENT_B = """JONES, MARY
Health Ins.# 9009876543
METFORMIN 500 MG TABLET
ONCE DAILY WITH FOOD
Qty:90 Repeats:2
Requesting: Dr. Alice Chen
MSP - 12345
"""

BIMBLE_PATIENT_A = """SMITH, JOHN
PHN: 9001234567
DOB: 1975-03-15 Sex: M
Drug Allergies: Penicillin
AMOXICILLIN 500 MG CAPSULE
1 CAPSULE THREE TIMES DAILY
Total Qty: 21 Refills: 0
Licence # 67890
"""

GENERIC_PATIENT_A = """Patient: Thompson, Robert
PHN: 9007654321
Drug: ATORVASTATIN 10 MG TABLET
Qty: 90 tabs
Sig: Take one tablet daily at bedtime
Refills: 3
Prescriber: Dr. B. Kumar
Rx Date: 2024-01-15
"""


# ---------------------------------------------------------------------------
# Helper: temporary training store
# ---------------------------------------------------------------------------

class _TempTraining:
    """Context manager that sets APPDATA to a temporary directory."""
    def __enter__(self):
        self.tmp = tempfile.mkdtemp()
        self.original_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.tmp
        # Reload feedback module constants with new env
        import importlib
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


# ---------------------------------------------------------------------------
# TEST GROUP 1: Cross-patient contamination (CRITICAL)
# ---------------------------------------------------------------------------

class TestCrossPatientContamination:
    """Verify that no field value from patient A can appear in a parse of patient B."""

    def test_llm_parser_returns_empty(self):
        """match_from_training() must always return {} — no data copying."""
        from ocr.llm_parser import match_from_training

        with _TempTraining() as ctx:
            # Save a correction for Patient A
            ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={
                    "patient_surname": "SMITH",
                    "patient_given": "JOHN",
                    "patient_phn": "9001234567",
                    "drug_name": "APO-NAPROXEN 500 MG TABLET",
                    "refills": "0",
                },
                fax_filename="patient_a.pdf",
            )
            # match_from_training for Patient B must return {}
            result = match_from_training(OSCAR_PATIENT_B)
            assert result == {}, (
                "match_from_training() must return {} — it must NEVER copy "
                "patient A's data into patient B's prescription."
            )

    def test_no_phn_cross_contamination_oscar(self):
        """Parsing patient B does not return patient A's PHN."""
        from ocr.parsers.oscar import parse

        result_a = parse(OSCAR_PATIENT_A)
        result_b = parse(OSCAR_PATIENT_B)

        assert result_a["patient_phn"] == "9001234567"
        assert result_b["patient_phn"] == "9009876543"
        assert result_a["patient_phn"] != result_b["patient_phn"], (
            "PHN cross-contamination: Patient A's PHN appeared in Patient B's result"
        )

    def test_no_name_cross_contamination_oscar(self):
        """Parsing patient B does not return patient A's name."""
        from ocr.parsers.oscar import parse

        result_a = parse(OSCAR_PATIENT_A)
        result_b = parse(OSCAR_PATIENT_B)

        assert result_a["patient_surname"] == "SMITH"
        assert result_b["patient_surname"] == "JONES"

    def test_no_drug_cross_contamination_oscar(self):
        """Patient A's drug name does not appear in patient B's result."""
        from ocr.parsers.oscar import parse

        result_b = parse(OSCAR_PATIENT_B)
        assert "NAPROXEN" not in result_b.get("drug_name", "").upper()

    def test_training_does_not_infect_new_parse(self):
        """Saving patient A as training does not change the parse of patient B."""
        from ocr.parser import parse_prescription

        with _TempTraining() as ctx:
            ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={
                    "patient_surname": "SMITH",
                    "patient_given": "JOHN",
                    "patient_phn": "9001234567",
                    "drug_name": "APO-NAPROXEN 500 MG TABLET",
                },
                fax_filename="patient_a.pdf",
            )
            result = parse_prescription(OSCAR_PATIENT_B)

            assert "9001234567" not in result.get("patient_phn", ""), (
                "Patient A's PHN 9001234567 appeared in parse of Patient B"
            )
            assert "SMITH" not in result.get("patient_surname", ""), (
                "Patient A's surname SMITH appeared in parse of Patient B"
            )
            assert "NAPROXEN" not in result.get("drug_name", "").upper(), (
                "Patient A's drug appeared in parse of Patient B"
            )


# ---------------------------------------------------------------------------
# TEST GROUP 2: PHN extraction — no DOB fallback
# ---------------------------------------------------------------------------

class TestPHNExtraction:
    def test_dob_not_used_as_phn_fallback(self):
        """DOB must never populate the PHN field."""
        from ocr.parser import parse_prescription

        text_no_phn = """Patient: Anderson, Lisa
DOB: 1980-05-20
Drug: METOPROLOL 25 MG TABLET
Qty: 30
Sig: Take one daily
"""
        result = parse_prescription(text_no_phn)
        phn = result.get("patient_phn", "")
        # 1980-05-20 or 19800520 must not appear as the PHN
        assert "1980" not in phn, f"DOB year 1980 appeared in PHN field: {phn!r}"
        assert phn == "" or phn.isdigit(), f"Unexpected PHN: {phn!r}"

    def test_phn_extracted_from_label(self):
        """PHN is correctly extracted when a label is present."""
        from ocr.parsers.oscar import parse

        result = parse(OSCAR_PATIENT_A)
        assert result["patient_phn"] == "9001234567"

    def test_missing_phn_is_blank(self):
        """Missing PHN is returned as empty string, not invented."""
        from ocr.parser import parse_prescription

        text = """Patient: Walker, James
Drug: RAMIPRIL 5 MG CAPSULE
Qty: 90
Sig: Take one capsule once daily
Refills: 2
"""
        result = parse_prescription(text)
        assert result.get("patient_phn", "") == ""


# ---------------------------------------------------------------------------
# TEST GROUP 3: Quantity — duration vs numeric
# ---------------------------------------------------------------------------

class TestQuantityParsing:
    def test_duration_qty_not_interpreted_as_tablet_count(self):
        """'Qty:2 wks' must NOT be parsed as 2 tablets."""
        from ocr.parsers.oscar import _parse_qty_expression

        result = _parse_qty_expression("2 wks")
        assert result["qty_type"] == "duration"
        assert result["duration_value"] == "2"
        assert result["duration_unit"] == "weeks"
        assert result["qty"] == "", (
            "qty (numeric dispensing quantity) must be empty for a duration"
        )

    def test_numeric_qty_parsed_correctly(self):
        from ocr.parsers.oscar import _parse_qty_expression

        result = _parse_qty_expression("90 tabs")
        assert result["qty_type"] == "numeric"
        assert result["qty"] == "90"
        assert "tab" in result["qty_unit"].lower()

    def test_duration_14_days(self):
        from ocr.parsers.oscar import _parse_qty_expression

        result = _parse_qty_expression("14 days")
        assert result["qty_type"] == "duration"
        assert result["duration_unit"] == "days"

    def test_qty_expression_preserved(self):
        """Original quantity expression is never discarded."""
        from ocr.parsers.oscar import parse

        result = parse(OSCAR_PATIENT_A)
        assert "2" in result.get("qty_original", "")


# ---------------------------------------------------------------------------
# TEST GROUP 4: Refills
# ---------------------------------------------------------------------------

class TestRefills:
    def test_explicit_zero_refills(self):
        """'Repeats: 0' is distinct from missing refill information."""
        from ocr.parsers.oscar import parse

        result = parse(OSCAR_PATIENT_A)
        assert result.get("refills") == "0"
        assert result.get("refills_explicit") is True

    def test_missing_refills_is_blank(self):
        from ocr.parser import parse_prescription

        text = """Patient: Brown, Karen
PHN: 9005551234
Drug: CETIRIZINE 10 MG TABLET
Qty: 30
Sig: Take one daily
"""
        result = parse_prescription(text)
        assert result.get("refills", "") == ""
        assert result.get("refills_explicit", False) is False

    def test_repeats_two(self):
        from ocr.parsers.oscar import parse

        result = parse(OSCAR_PATIENT_B)
        assert result.get("refills") == "2"


# ---------------------------------------------------------------------------
# TEST GROUP 5: Rx Date — requires explicit label
# ---------------------------------------------------------------------------

class TestRxDate:
    def test_arbitrary_date_not_captured(self):
        """An unlabelled date in the document body must NOT become the rx_date."""
        from ocr.parser import parse_prescription

        text = """Patient: Davis, Tom
PHN: 9001112222
Invoice Date: 2024-02-20
Drug: LISINOPRIL 5 MG TABLET
Qty: 30
Sig: Take one daily
"""
        result = parse_prescription(text)
        # "Invoice Date" is not a prescription date label — must be blank
        assert result.get("rx_date", "") == "", (
            f"Non-prescription date appeared as rx_date: {result.get('rx_date')!r}"
        )

    def test_rx_date_extracted_with_label(self):
        from ocr.parser import parse_prescription

        text = """Patient: Evans, Sue
PHN: 9003334444
Drug: AMLODIPINE 5 MG TABLET
Qty: 90
Sig: Take one daily
Refills: 3
Rx Date: 2024-03-10
"""
        result = parse_prescription(text)
        assert result.get("rx_date") == "2024-03-10"


# ---------------------------------------------------------------------------
# TEST GROUP 6: Format detection
# ---------------------------------------------------------------------------

class TestFormatDetection:
    def test_oscar_detected(self):
        from ocr.format_detector import detect_format

        assert detect_format(OSCAR_PATIENT_A) == "oscar"

    def test_bimble_detected(self):
        from ocr.format_detector import detect_format

        assert detect_format(BIMBLE_PATIENT_A) == "bimble"

    def test_generic_detected(self):
        from ocr.format_detector import detect_format

        assert detect_format(GENERIC_PATIENT_A) == "generic"

    def test_unknown_returns_unknown_or_generic(self):
        from ocr.format_detector import detect_format

        result = detect_format("Random text with no prescription markers")
        assert result in ("unknown", "generic")


# ---------------------------------------------------------------------------
# TEST GROUP 7: Feedback / training management
# ---------------------------------------------------------------------------

class TestFeedback:
    def test_save_and_load(self):
        with _TempTraining() as ctx:
            ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={"patient_surname": "SMITH"},
                fax_filename="test.pdf",
            )
            examples = ctx.feedback.load_examples()
            assert len(examples) == 1
            assert examples[0]["corrected_fields"]["patient_surname"] == "SMITH"
            assert examples[0]["raw_text"] == OSCAR_PATIENT_A

    def test_schema_v2_fields_present(self):
        with _TempTraining() as ctx:
            ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={"patient_surname": "SMITH"},
                fax_filename="test.pdf",
            )
            examples = ctx.feedback.load_examples()
            ex = examples[0]
            assert "sample_id" in ex
            assert "content_hash" in ex
            assert "schema_version" in ex
            assert ex["schema_version"] == 2

    def test_duplicate_content_detection(self):
        """Identical raw_text produces the same content_hash."""
        from ocr.feedback import _hash_text

        h1 = _hash_text(OSCAR_PATIENT_A)
        h2 = _hash_text(OSCAR_PATIENT_A)
        assert h1 == h2

        h3 = _hash_text(OSCAR_PATIENT_B)
        assert h1 != h3

    def test_v1_migration(self):
        """v1 record (no sample_id) is migrated transparently."""
        from ocr.feedback import _migrate_v1

        v1 = {
            "timestamp": "2024-01-01T10-00-00",
            "fax_filename": "old.pdf",
            "raw_text": OSCAR_PATIENT_A,
            "corrected_fields": {"patient_surname": "SMITH"},
        }
        v2 = _migrate_v1(v1)
        assert "sample_id" in v2
        assert "content_hash" in v2
        assert v2["schema_version"] == 2

    def test_import_zip_path_traversal_blocked(self):
        """ZIP entries with path traversal are rejected."""
        from ocr.feedback import _safe_archive_name

        # These paths must be blocked regardless
        assert not _safe_archive_name("../evil.json")
        assert not _safe_archive_name("/absolute/path.json")
        assert not _safe_archive_name("a/b/c/deep.json")  # > 2 parts

        # One-level subdirs are allowed (dataset ZIPs use train/, validation/, test/)
        assert _safe_archive_name("subdir/file.json")
        assert _safe_archive_name("train/rx_001.json")

        # Extension check is NOT done here — import_zip skips non-.json separately
        assert _safe_archive_name("file.txt")

        # Flat JSON is always OK
        assert _safe_archive_name("valid-sample.json")

    def test_import_new_only_skips_existing_id(self):
        import zipfile
        import io

        with _TempTraining() as ctx:
            # Save a sample first
            sid = str(uuid.uuid4())
            path = ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={"patient_surname": "SMITH"},
                fax_filename="existing.pdf",
                sample_id=sid,
            )
            original_count = ctx.feedback.count()

            # Build a zip with the same sample_id
            incoming = {
                "schema_version": 2,
                "sample_id": sid,
                "timestamp": "2024-06-01T00:00:00+00:00",
                "fax_filename": "incoming.pdf",
                "content_hash": ctx.feedback._hash_text(OSCAR_PATIENT_A + " modified"),
                "raw_text": OSCAR_PATIENT_A + " modified",
                "corrected_fields": {"patient_surname": "SMITH-MODIFIED"},
                "document_format": "oscar",
                "medications": [],
                "is_synthetic": False,
                "correction_history": [],
            }
            zip_path = str(Path(ctx.tmp) / "test_import.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("sample.json", json.dumps(incoming))

            summary = ctx.feedback.import_zip(zip_path, mode="new_only")
            assert summary.skipped >= 1
            assert ctx.feedback.count() == original_count  # nothing added

    def test_synthetic_flag_preserved(self):
        with _TempTraining() as ctx:
            ctx.feedback.save_correction(
                raw_text=OSCAR_PATIENT_A,
                corrected_fields={"patient_surname": "SYNTHETIC_SMITH"},
                fax_filename="synthetic.pdf",
                is_synthetic=True,
            )
            examples = ctx.feedback.load_examples()
            assert any(ex.get("is_synthetic") for ex in examples)
