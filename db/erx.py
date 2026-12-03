"""WinRx ERX table helpers — insert fax-sourced electronic prescriptions."""
import logging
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

# Free text may be shortened to fit; anything clinical must never be cut silently.
TRIMMABLE = {"XNOTE", "XUSERNOTE"}

FIELD_LABELS = {
    "XSURNAME": "Patient surname", "XGIVEN": "Patient given name", "XPHN": "PHN",
    "XDRUG": "Drug", "XQTY": "Quantity", "XSIG": "Sig / directions",
    "XREFILLS": "Refills", "XDRSURNAME": "Prescriber surname", "XDRGIVEN": "Prescriber given name",
    "XAssignToERxUser".upper(): "eRx user (Settings)", "XBR": "eRx branch (Settings)",
}

# How WinRx itself marks an eRx created from a fax (seen in its own ERX rows).
WINRX_FAX_ERX_ID = "FAX"
WINRX_FAX_ERX_STATUS = "F"


def _erx_schema(config) -> dict[str, dict]:
    """Column name (upper case) → {name, type, max_len, identity} for dbo.ERX; {} if unavailable."""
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
                row[0].upper(): {"name": row[0],
                                 "type": (row[1] or "").lower(),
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


def split_prescriber(name: str) -> tuple[str, str]:
    """'Dr. Jane Q Smith' or 'SMITH, JANE Q' → ('SMITH'/'Smith', 'Jane Q')."""
    name = (name or "").strip()
    for prefix in ("dr.", "dr "):
        if name.lower().startswith(prefix):
            name = name[len(prefix):].strip()
    if "," in name:
        surname, given = name.split(",", 1)
        return surname.strip(), given.strip()
    parts = name.split()
    if not parts:
        return "", ""
    return parts[-1], " ".join(parts[:-1])


def insert_fax_erx(config, fields: dict) -> tuple[Optional[str], Optional[str]]:
    """Insert a fax-sourced prescription into the WinRx ERX table, the way WinRx records its own.

    fields keys (all optional except noted):
        patient_surname, patient_given, patient_phn,
        drug_name, qty, sig, refills,
        dr_name, dr_number, note (free-text note), fax_source (file path)

    Returns (key, None) on success, (None, error_message) on failure.
    """
    if not HAS_PYODBC:
        msg = "pyodbc not available — cannot insert ERX"
        logger.error(msg)
        return None, msg

    user = (getattr(config, "erx_assign_user", "") or "").strip().upper()
    branch = (getattr(config, "erx_branch", "") or "").strip()
    if not user:
        return None, ("Set the WinRx user to assign eRx to in Settings → WinRx Database "
                      "(for example DB), then try again.")

    schema = _erx_schema(config)
    if not schema:
        msg = "Could not read the WinRx ERX table layout — check the SQL Server connection"
        logger.error(msg)
        return None, msg

    medications = fields.get("medications", [fields])
    if not medications or any(not med.get("drug_name", "").strip() for med in medications):
        return None, "Enter a drug name for each medication."

    try:
        statements = []
        for med in medications:
            values = dict(fields, **med)
            statements.append(_prepare_insert(values, schema, user, branch))
        keys = []
        with _conn(config) as cn:
            cur = cn.cursor()
            for sql, params, key_col in statements:
                cur.execute(sql, params)
                row = cur.fetchone() if key_col else None
                keys.append(str(row[0]) if row else WINRX_FAX_ERX_ID)
            cn.commit()
        return ", ".join(keys), None
    except Exception as e:
        logger.error("ERX insert failed: %s", e)
        return None, str(e)


def _prepare_insert(fields, schema, user, branch):
    dr_surname, dr_given = split_prescriber(fields.get("dr_name") or "")
    note = (fields.get("note") or "").strip()
    licence = (fields.get("dr_number") or "").strip()
    if licence:
        # Licence first: the note is shortened from the end when it doesn't fit.
        note = f"Prescriber licence #{licence} | {note}" if note else f"Prescriber licence #{licence}"

    candidate: dict = {
        "XID":              WINRX_FAX_ERX_ID,
        "XSTATUS":          WINRX_FAX_ERX_STATUS,
        "XBR":              branch,
        "XASSIGNTOERXUSER": user,
        "XASSIGNEDUSER":    user,
        "XSURNAME":         fields.get("patient_surname") or "",
        "XGIVEN":           fields.get("patient_given")   or "",
        "XPHN":             fields.get("patient_phn")     or "",
        "XDRUG":            fields.get("drug_name")       or "",
        "XNOTE":            fields.get("drug_name")       or "",
        "XQTY":             fields.get("qty")             or "",
        "XSIG":             fields.get("sig")             or "",
        "XREFILLS":         fields.get("refills")         or "",
        "XDRSURNAME":       dr_surname,
        "XDRGIVEN":         dr_given,
        "XUSERNOTE":        note,
    }
    inserts = {k: v for k, v in candidate.items() if k in schema and v != ""}
    if "XDRUG" not in inserts:
        msg = "No matching ERX columns found — cannot insert (check SQL Server connection)"
        logger.error(msg)
        raise ValueError(msg)

    inserts, problems = _fit_to_schema(inserts, schema)
    if problems:
        msg = ("Some fields are longer than WinRx allows. Shorten them and try again:\n  "
               + "\n  ".join(problems))
        logger.warning("ERX insert blocked: %s", "; ".join(problems))
        raise ValueError(msg)

    cols = ", ".join(f"[{schema[k]['name']}]" for k in inserts)
    placeholders = ", ".join("?" * len(inserts))
    key_col = next((info["name"] for info in schema.values() if info["identity"]), None)
    output = f" OUTPUT INSERTED.[{key_col}]" if key_col else ""
    sql = f"INSERT INTO dbo.ERX ({cols}){output} VALUES ({placeholders})"

    return sql, list(inserts.values()), key_col
