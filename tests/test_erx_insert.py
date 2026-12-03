from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from db import erx


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self._result = []

    def execute(self, sql, params=None):
        if "INFORMATION_SCHEMA" in sql:
            self._result = self.db.schema_rows
        else:
            self.db.inserts.append((sql, list(params or [])))
            self._result = [(2505,)]

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result[0] if self._result else None


class FakeDB:
    def __init__(self, schema_rows):
        self.schema_rows = schema_rows
        self.inserts = []

    @contextmanager
    def conn(self, config):
        db = self

        class Conn:
            def cursor(self):
                return FakeCursor(db)

            def commit(self):
                pass

        yield Conn()


def _winrx_schema(sig_len=1000):
    """The pharmacy's real ERX layout (column, type, max length, identity)."""
    return [
        ("XNUM", "varchar", 20, 0), ("XBR", "nvarchar", 3, 0), ("XID", "varchar", 7, 0),
        ("XQTY", "varchar", 10, 0), ("XDRUG", "varchar", 100, 0), ("XSIG", "nvarchar", sig_len, 0),
        ("XDRSURNAME", "varchar", 20, 0), ("XDRGIVEN", "varchar", 12, 0),
        ("XSTATUS", "nvarchar", 1, 0), ("XPHN", "varchar", 15, 0),
        ("XSURNAME", "varchar", 30, 0), ("XGIVEN", "varchar", 30, 0),
        ("XNOTE", "text", 2147483647, 0), ("XKEY", "int", None, 1),
        ("XREFILLS", "nvarchar", 3, 0), ("XUSERNOTE", "varchar", 40, 0),
        ("XSOURCE", "varchar", 10, 0),
        ("XAssignToERxUser", "varchar", 3, 0), ("XASSIGNEDUSER", "varchar", 3, 0),
    ]


@pytest.fixture
def fake(monkeypatch):
    def install(rows):
        db = FakeDB(rows)
        monkeypatch.setattr(erx, "HAS_PYODBC", True)
        monkeypatch.setattr(erx, "_conn", db.conn)
        return db
    return install


CONFIG = SimpleNamespace(erx_assign_user="db", erx_branch="A")
FIELDS = {"patient_surname": "LAW", "patient_given": "BEATRICE", "patient_phn": "9876543210",
          "drug_name": "ASA 81 MG", "sig": "1 TAB DAILY", "qty": "90", "refills": "3",
          "dr_name": "Dr. Jane Q Smith", "dr_number": "12345", "note": "Fax OCR via text-layer"}


def _row(db):
    sql, params = db.inserts[0]
    cols = [c.strip(" []") for c in sql.split("(")[1].split(")")[0].split(",")]
    return sql, dict(zip(cols, params))


def test_insert_matches_winrx_own_faxed_erx(fake):
    db = fake(_winrx_schema())
    key, err = erx.insert_fax_erx(CONFIG, FIELDS)
    assert err is None and key == "2505"
    sql, row = _row(db)
    assert "OUTPUT INSERTED.[XKEY]" in sql
    assert row["XID"] == "FAX" and row["XSTATUS"] == "F" and row["XBR"] == "A"
    assert row["XAssignToERxUser"] == "DB" and row["XASSIGNEDUSER"] == "DB"
    assert "XSOURCE" not in row and "XNUM" not in row
    assert row["XDRUG"] == row["XNOTE"] == "ASA 81 MG"
    assert row["XREFILLS"] == "3"
    assert row["XDRSURNAME"] == "Smith" and row["XDRGIVEN"] == "Jane Q"
    assert "licence #12345" in row["XUSERNOTE"]


def test_missing_user_setting_blocks_insert(fake):
    db = fake(_winrx_schema())
    key, err = erx.insert_fax_erx(SimpleNamespace(erx_assign_user="", erx_branch="A"), FIELDS)
    assert key is None and "Settings → WinRx Database" in err
    assert db.inserts == []


def test_long_sig_is_blocked_with_clear_message(fake):
    db = fake(_winrx_schema(sig_len=5))
    key, err = erx.insert_fax_erx(CONFIG, FIELDS)
    assert key is None
    assert "Sig / directions: 11 characters, WinRx allows 5" in err
    assert db.inserts == []


def test_long_note_is_shortened_not_blocked(fake):
    db = fake(_winrx_schema())
    fields = dict(FIELDS, note="x" * 200)
    key, err = erx.insert_fax_erx(CONFIG, fields)
    assert err is None
    assert len(_row(db)[1]["XUSERNOTE"]) == 40


def test_long_prescriber_given_name_is_reported_not_cut(fake):
    db = fake(_winrx_schema())
    fields = dict(FIELDS, dr_name="Alexandrina Victoria Smith")
    key, err = erx.insert_fax_erx(CONFIG, fields)
    assert key is None and "Prescriber given name: 20 characters, WinRx allows 12" in err


def test_unreadable_schema_reports_connection_problem(fake):
    fake([])
    key, err = erx.insert_fax_erx(CONFIG, FIELDS)
    assert key is None and "SQL Server connection" in err


@pytest.mark.parametrize("name, expected", [
    ("Dr. Jane Q Smith", ("Smith", "Jane Q")),
    ("SMITH, JANE", ("SMITH", "JANE")),
    ("Dr Smith", ("Smith", "")),
    ("", ("", "")),
])
def test_split_prescriber(name, expected):
    assert erx.split_prescriber(name) == expected


def test_multiple_reviewed_medications_are_inserted_in_order(fake):
    db = fake(_winrx_schema())
    meds = [{"drug_name": "First", "sig": "Directions A"},
            {"drug_name": "Second", "sig": "Directions B"}]
    _, err = erx.insert_fax_erx(CONFIG, {"medications": meds})
    assert err is None
    assert len(db.inserts) == 2
    for (_, params), med in zip(db.inserts, meds):
        assert med["drug_name"] in params and med["sig"] in params


def test_invalid_later_medication_blocks_entire_submission(fake):
    db = fake(_winrx_schema(sig_len=5))
    meds = [{"drug_name": "First"}, {"drug_name": "Second", "sig": "Too long"}]
    _, err = erx.insert_fax_erx(CONFIG, {"medications": meds})
    assert "Sig / directions" in err
    assert db.inserts == []
