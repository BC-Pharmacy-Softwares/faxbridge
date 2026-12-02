from contextlib import contextmanager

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
            self._result = [(4242,)]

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


def _schema(xid=("int", None, 1), note_len=100, sig_len=60):
    rows = [
        ("XID", *xid),
        ("XSURNAME", "varchar", 30, 0), ("XGIVEN", "varchar", 30, 0),
        ("XDRUG", "varchar", 60, 0), ("XSIG", "varchar", sig_len, 0),
        ("XQTY", "varchar", 10, 0), ("XUSERNOTE", "varchar", note_len, 0),
        ("XSOURCE", "varchar", 10, 0), ("XSTATUS", "char", 1, 0),
    ]
    return rows


@pytest.fixture
def fake(monkeypatch):
    def install(rows):
        db = FakeDB(rows)
        monkeypatch.setattr(erx, "HAS_PYODBC", True)
        monkeypatch.setattr(erx, "_conn", db.conn)
        return db
    return install


FIELDS = {"patient_surname": "LAW", "patient_given": "BEATRICE", "drug_name": "AMOXICILLIN 500MG",
          "sig": "1 CAP TID X 10 DAYS", "qty": "30", "note": "Fax OCR via text-layer: fax.pdf"}


def test_identity_xid_uses_output_and_sends_no_xid(fake):
    db = fake(_schema())
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert err is None and xid == "4242"
    sql, params = db.inserts[0]
    assert "OUTPUT INSERTED.XID VALUES" in sql and "XID," not in sql.split("(")[1]


def test_long_sig_is_blocked_with_clear_message(fake):
    db = fake(_schema(sig_len=10))
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert xid is None
    assert "Sig / directions: 19 characters, WinRx allows 10" in err
    assert db.inserts == []


def test_long_note_is_shortened_not_blocked(fake):
    db = fake(_schema(note_len=12))
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert err is None
    sql, params = db.inserts[0]
    assert "Fax OCR via " in params and all(len(p) <= 60 for p in params if isinstance(p, str))


def test_short_text_xid_fits_column(fake):
    db = fake(_schema(xid=("varchar", 20, 0)))
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert err is None and len(xid) == 20
    assert db.inserts[0][1][0] == xid


def test_numeric_xid_without_identity_takes_next_number(fake):
    db = fake(_schema(xid=("int", None, 0)))
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert err is None and xid == "4242"
    assert "SELECT ISNULL(MAX(XID), 0) + 1" in db.inserts[0][0]


def test_unreadable_schema_reports_connection_problem(fake):
    fake([])
    xid, err = erx.insert_fax_erx(object(), FIELDS)
    assert xid is None and "SQL Server connection" in err
