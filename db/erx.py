"""WinRx ERX table helpers — insert fax-sourced electronic prescriptions."""
import logging
import uuid
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import pyodbc
    HAS_PYODBC = True
except ImportError:
    HAS_PYODBC = False


def _conn(config):
    from db.winrx import _conn as _base_conn
    return _base_conn(config)


def _erx_columns(config) -> list[str]:
    """Introspect the ERX table to get available column names."""
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME = 'ERX' ORDER BY ORDINAL_POSITION"
            )
            return [row[0] for row in cur.fetchall()]
    except Exception as e:
        logger.warning("Could not introspect ERX columns: %s", e)
        return []


def insert_fax_erx(config, fields: dict) -> Optional[int]:
    """Insert a fax-sourced prescription into the WinRx ERX table.

    fields keys (all optional except noted):
        patient_surname, patient_given, patient_phn,
        drug_name, qty, sig, refills,
        dr_name, dr_number, note (free-text note), fax_source (file path)

    Returns the inserted row ID, or None on failure.
    """
    if not HAS_PYODBC:
        logger.error("pyodbc not available — cannot insert ERX")
        return None

    # Discover which columns actually exist so we don't crash on schema mismatches
    available = set(_erx_columns(config))
    if not available:
        # Fallback: attempt insert with the minimal known columns
        available = {
            "XSURNAME", "XGIVEN", "XPHN", "XNUM", "XQTY",
            "XNOTE", "XSTATUS", "XSOURCE", "XUSERNOTE", "XBR",
            "XDRUG", "XSIG", "XREFILL", "XDRNAME", "XDRNUMBER",
        }

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    xid  = str(uuid.uuid4())[:36]

    # Build column→value mapping, only including columns that exist
    candidate: dict = {
        "XSURNAME":   (fields.get("patient_surname") or "")[:50],
        "XGIVEN":     (fields.get("patient_given")   or "")[:50],
        "XPHN":       (fields.get("patient_phn")     or "")[:20],
        "XDRUG":      (fields.get("drug_name")        or "")[:100],
        "XQTY":       (fields.get("qty")              or "")[:20],
        "XSIG":       (fields.get("sig")              or "")[:255],
        "XREFILL":    (fields.get("refills")          or "0")[:10],
        "XDRNAME":    (fields.get("dr_name")          or "")[:100],
        "XDRNUMBER":  (fields.get("dr_number")        or "")[:20],
        "XNOTE":      (fields.get("drug_name")        or "")[:255],
        "XUSERNOTE":  (fields.get("note")             or "")[:500],
        "XSOURCE":    "FAX",
        "XSTATUS":    "P",   # Pending — pharmacist will process in WinRx
        "XNUM":       "",
        "XBR":        "1",
    }

    # Remove columns that don't exist in this WinRx install
    inserts = {k: v for k, v in candidate.items() if k in available}

    if not inserts:
        logger.error("No matching ERX columns found — cannot insert")
        return None

    cols = ", ".join(inserts.keys())
    placeholders = ", ".join("?" * len(inserts))
    sql = f"INSERT INTO dbo.ERX ({cols}) OUTPUT INSERTED.XID VALUES ({placeholders})"

    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(sql, list(inserts.values()))
            row = cur.fetchone()
            cn.commit()
            inserted_id = row[0] if row else None
            logger.info("ERX inserted: id=%s drug=%s patient=%s %s",
                        inserted_id,
                        fields.get("drug_name", "?"),
                        fields.get("patient_surname", "?"),
                        fields.get("patient_given", ""))
            return inserted_id
    except Exception as e:
        logger.error("ERX insert failed: %s", e)
        return None


def get_erx_pending(config, limit: int = 100) -> list[dict]:
    """Return pending fax-sourced ERX records (XSOURCE='FAX', XSTATUS='P')."""
    if not HAS_PYODBC:
        return []
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                f"""
                SELECT TOP {limit}
                    XID, XSURNAME, XGIVEN, XPHN, XDRUG, XQTY, XSIG,
                    XREFILL, XDRNAME, XSTATUS, XSOURCE, XUSERNOTE
                FROM dbo.ERX
                WHERE XSOURCE = 'FAX' AND XSTATUS = 'P'
                ORDER BY XID DESC
                """
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    except Exception as e:
        logger.warning("get_erx_pending: %s", e)
        return []
