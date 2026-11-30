"""WinRx SQL Server helpers — read-only queries used by inbox and send-log tabs."""
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# pyodbc is optional — Windows-only runtime dep
try:
    import pyodbc
    HAS_PYODBC = True
except ImportError:
    HAS_PYODBC = False


def _conn(config):
    """Return a pyodbc connection using config.sql_server / sql_database."""
    server   = getattr(config, "sql_server",   r"localhost\SQLEXPRESS")
    database = getattr(config, "sql_database",  "winrxdata")
    cs = (
        f"DRIVER={{ODBC Driver 17 for SQL Server}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        "Trusted_Connection=yes;"
    )
    return pyodbc.connect(cs, timeout=5)


# ── Inbound inbox ─────────────────────────────────────────────────────────────

def get_received_faxes(config, limit: int = 200) -> list[dict]:
    """Return rows from WINMAIL_RECEIVED, newest first."""
    if not HAS_PYODBC:
        return []
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                f"""
                SELECT TOP {limit}
                    ID, EntryDate, NAME, FAXNUM, PAGES,
                    FILENAME, Unread, Note, SRFaxID
                FROM dbo.WINMAIL_RECEIVED
                ORDER BY ID DESC
                """
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    except Exception as e:
        logger.warning("get_received_faxes: %s", e)
        return []


def mark_read(config, fax_id: int) -> None:
    """Set Unread=0 for a received fax row."""
    if not HAS_PYODBC:
        return
    try:
        with _conn(config) as cn:
            cn.cursor().execute(
                "UPDATE dbo.WINMAIL_RECEIVED SET Unread=0 WHERE ID=?", fax_id
            )
            cn.commit()
    except Exception as e:
        logger.warning("mark_read(%s): %s", fax_id, e)


# ── Send log ──────────────────────────────────────────────────────────────────

def get_send_log(config, limit: int = 200) -> list[dict]:
    """Return rows from WINMAIL_SENDLOG, newest first."""
    if not HAS_PYODBC:
        return []
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                f"""
                SELECT TOP {limit}
                    ID, EntryDate, NAME, FAXNUM,
                    FILENAME, SRFaxID, SRFaxFileName
                FROM dbo.WINMAIL_SENDLOG
                ORDER BY ID DESC
                """
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    except Exception as e:
        logger.warning("get_send_log: %s", e)
        return []


# ── SRFax credentials ─────────────────────────────────────────────────────────

def get_srfax_credentials(config) -> tuple[str, str, str]:
    """Return (access_id, access_pwd, caller_id) from SRFAX table."""
    if not HAS_PYODBC:
        return "", "", ""
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                "SELECT TOP 1 SRFAXSETTING1, SRFAXSETTING2, SRFAXSETTING3 FROM dbo.SRFAX"
            )
            row = cur.fetchone()
            if row:
                return str(row[0] or ""), str(row[1] or ""), str(row[2] or "")
    except Exception as e:
        logger.warning("get_srfax_credentials: %s", e)
    return "", "", ""
