"""WinRx ERX table helpers — insert fax-sourced electronic prescriptions."""
import logging
import uuid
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


STRING_TYPES = {"char", "varchar", "nchar", "nvarchar", "text", "ntext"}
NUMERIC_TYPES = {"int", "bigint", "smallint", "tinyint", "numeric", "decimal"}

# Free text may be shortened to fit; anything clinical must never be cut silently.
TRIMMABLE = {"XNOTE", "XUSERNOTE"}

FIELD_LABELS = {
    "XSURNAME": "Patient surname", "XGIVEN": "Patient given name", "XPHN": "PHN",
    "XDRUG": "Drug", "XQTY": "Quantity", "XSIG": "Sig / directions",
    "XREFILL": "Refills", "XDRNAME": "Prescriber name", "XDRNUMBER": "Prescriber number",
}


def _erx_schema(config) -> dict[str, dict]:
    """Column name → {type, max_len, identity} for dbo.ERX; {} if unavailable."""
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, "
                "COLUMNPROPERTY(OBJECT_ID('dbo.ERX'), COLUMN_NAME, 'IsIdentity') "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME = 'ERX' ORDER BY ORDINAL_POSITION"
            )
            return {
                row[0].upper(): {"type": (row[1] or "").lower(),
                                 "max_len": row[2],
                                 "identity": bool(row[3])}
                for row in cur.fetchall()
            }
    except Exception as e:
        logger.warning("Could not introspect ERX columns: %s", e)
        return {}


def _fit_to_schema(values: dict, schema: dict) -> tuple[dict, list[str]]:
    """Trim free-text values to their column size; report clinical values that don't fit."""
    fitted, problems = {}, []
    for col, val in values.items():
        info = schema.get(col, {})
        max_len = info.get("max_len")
        if (isinstance(val, str) and info.get("type") in STRING_TYPES
                and max_len and max_len > 0 and len(val) > max_len):
            if col in TRIMMABLE:
                logger.info("ERX %s shortened from %d to %d characters", col, len(val), max_len)
                val = val[:max_len]
            else:
                label = FIELD_LABELS.get(col, col)
                problems.append(f"{label}: {len(val)} characters, WinRx allows {max_len}")
        fitted[col] = val
    return fitted, problems


def insert_fax_erx(config, fields: dict) -> tuple[Optional[str], Optional[str]]:
    """Insert a fax-sourced prescription into the WinRx ERX table.

    fields keys (all optional except noted):
        patient_surname, patient_given, patient_phn,
        drug_name, qty, sig, refills,
        dr_name, dr_number, note (free-text note), fax_source (file path)

    Returns (xid, None) on success, (None, error_message) on failure.
    """
    if not HAS_PYODBC:
        msg = "pyodbc not available — cannot insert ERX"
        logger.error(msg)
        return None, msg

    # Discover which columns actually exist (and their sizes) so we don't crash on schema mismatches
    schema = _erx_schema(config)
    if not schema:
        msg = "Could not read the WinRx ERX table layout — check the SQL Server connection"
        logger.error(msg)
        return None, msg

    candidate: dict = {
        "XSURNAME":   fields.get("patient_surname") or "",
        "XGIVEN":     fields.get("patient_given")   or "",
        "XPHN":       fields.get("patient_phn")     or "",
        "XDRUG":      fields.get("drug_name")        or "",
        "XQTY":       fields.get("qty")              or "",
        "XSIG":       fields.get("sig")              or "",
        "XREFILL":    fields.get("refills")          or "0",
        "XDRNAME":    fields.get("dr_name")          or "",
        "XDRNUMBER":  fields.get("dr_number")        or "",
        "XNOTE":      fields.get("drug_name")        or "",
        "XUSERNOTE":  fields.get("note")             or "",
        "XSOURCE":    "FAX",
        "XSTATUS":    "P",   # Pending — pharmacist will process in WinRx
        "XNUM":       "",
        "XBR":        "1",
    }
    inserts = {k: v for k, v in candidate.items() if k in schema}
    if not inserts:
        msg = "No matching ERX columns found — cannot insert (check SQL Server connection)"
        logger.error(msg)
        return None, msg

    inserts, problems = _fit_to_schema(inserts, schema)
    if problems:
        msg = ("Some fields are longer than WinRx allows. Shorten them and try again:\n  "
               + "\n  ".join(problems))
        logger.warning("ERX insert blocked: %s", "; ".join(problems))
        return None, msg

    xid_info = schema.get("XID")
    xid_mode = "none"
    if xid_info:
        xid_mode = "identity" if xid_info["identity"] else (
            "next" if xid_info["type"] in NUMERIC_TYPES else "uuid")

    final: dict = {}
    xid = None
    if xid_mode == "uuid":
        max_len = xid_info.get("max_len") or 36
        xid = str(uuid.uuid4()) if max_len < 0 or max_len >= 36 else uuid.uuid4().hex[:max_len]
        final["XID"] = xid
    final.update(inserts)

    cols = ", ".join(final.keys())
    placeholders = ", ".join("?" * len(final))
    if xid_mode == "next":
        sql = (f"INSERT INTO dbo.ERX (XID, {cols}) OUTPUT INSERTED.XID "
               f"SELECT ISNULL(MAX(XID), 0) + 1, {placeholders} "
               f"FROM dbo.ERX WITH (UPDLOCK, HOLDLOCK)")
    elif xid_mode == "identity":
        sql = f"INSERT INTO dbo.ERX ({cols}) OUTPUT INSERTED.XID VALUES ({placeholders})"
    else:
        sql = f"INSERT INTO dbo.ERX ({cols}) VALUES ({placeholders})"
    output = xid_mode in ("identity", "next")

    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(sql, list(final.values()))
            if output:
                row = cur.fetchone()
                inserted_id = str(row[0]) if row else None
            else:
                inserted_id = xid
            cn.commit()
            logger.info("ERX inserted: id=%s drug=%s patient=%s %s",
                        inserted_id,
                        fields.get("drug_name", "?"),
                        fields.get("patient_surname", "?"),
                        fields.get("patient_given", ""))
            return inserted_id, None
    except Exception as e:
        logger.error("ERX insert failed: %s", e)
        return None, str(e)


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
