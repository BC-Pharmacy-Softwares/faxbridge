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


_DRIVER_PREFERENCE = (
    "ODBC Driver 18 for SQL Server",
    "ODBC Driver 17 for SQL Server",
    "ODBC Driver 13 for SQL Server",
    "SQL Server Native Client 11.0",
    "SQL Server",
)


def pick_driver() -> str:
    """Return the best SQL Server ODBC driver installed on this machine."""
    installed = set(pyodbc.drivers()) if HAS_PYODBC else set()
    for name in _DRIVER_PREFERENCE:
        if name in installed:
            return name
    raise RuntimeError(
        "No SQL Server ODBC driver installed. Install 'ODBC Driver 18 for SQL Server' from Microsoft. "
        f"Found: {', '.join(sorted(installed)) or 'none'}"
    )


def build_conn_str(server: str, database: str, username: str = "", password: str = "") -> str:
    """SQL auth when username is set, otherwise Windows Authentication."""
    driver = pick_driver()
    cs = f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
    # Driver 18 encrypts by default and rejects SQL Express's self-signed cert
    if driver.startswith("ODBC Driver 18"):
        cs += "Encrypt=yes;TrustServerCertificate=yes;"
    if username:
        pwd = password.replace("}", "}}")
        cs += f"UID={username};PWD={{{pwd}}};"
    else:
        cs += "Trusted_Connection=yes;"
    return cs


def _conn(config):
    """Return a pyodbc connection using the configured server and credentials."""
    cs = build_conn_str(
        getattr(config, "sql_server",   r"localhost\SQLEXPRESS"),
        getattr(config, "sql_database", "winrxdata"),
        getattr(config, "sql_username", "").strip(),
        getattr(config, "sql_password", ""),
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

def _table_columns(cur, table: str) -> list[str]:
    """Actual column names of dbo.<table>, in table order."""
    cur.execute(f"SELECT TOP 0 * FROM dbo.[{table}]")
    return [d[0] for d in cur.description]


def _newest_first_column(cur, table: str, cols: list[str]) -> str:
    """Pick the column that best orders rows newest-first: identity, then an *ID, then a date."""
    try:
        cur.execute("SELECT name FROM sys.identity_columns WHERE object_id = OBJECT_ID(?)",
                    f"dbo.{table}")
        row = cur.fetchone()
        if row and row[0] in cols:
            return row[0]
    except Exception as e:
        logger.debug("identity lookup on %s failed: %s", table, e)
    for c in cols:
        if c.upper() in ("SENDID", "ID", "LOGID", "FAXID"):
            return c
    for c in cols:
        if c.upper().endswith("ID") and "SRFAX" not in c.upper():
            return c
    for c in cols:
        if "DATE" in c.upper():
            return c
    return cols[0]


def get_send_log(config, limit: int = 200) -> tuple[list[str], list[dict]]:
    """Return (column names, rows) from WINMAIL_SENDLOG, newest first.

    Reads whatever columns the installed WinRx version has instead of assuming
    names. Raises on connection or query errors so the caller can show them.
    """
    if not HAS_PYODBC:
        raise RuntimeError("pyodbc is not installed")
    with _conn(config) as cn:
        cur = cn.cursor()
        cols = _table_columns(cur, "WINMAIL_SENDLOG")
        order = _newest_first_column(cur, "WINMAIL_SENDLOG", cols)
        logger.info("WINMAIL_SENDLOG columns: %s (ordered by %s)", ", ".join(cols), order)
        cur.execute(f"SELECT TOP {int(limit)} * FROM dbo.WINMAIL_SENDLOG ORDER BY [{order}] DESC")
        names = [d[0] for d in cur.description]
        return names, [dict(zip(names, row)) for row in cur.fetchall()]


# ── Inbound fax insert ────────────────────────────────────────────────────────

def _winmail_received_columns(cn) -> set[str]:
    """Return the actual column names of WINMAIL_RECEIVED (lower-cased)."""
    try:
        cur = cn.cursor()
        cur.execute("SELECT TOP 0 * FROM dbo.WINMAIL_RECEIVED")
        return {d[0].lower() for d in cur.description}
    except Exception:
        return set()


def insert_received_fax(config, file_path: str, sender_name: str = "",
                        sender_fax: str = "", note: str = "") -> Optional[int]:
    """Insert a row into WINMAIL_RECEIVED so the fax appears in the Fax Inbox tab.

    Called by FaxCopier after it copies a file to winrx_fax_folder.
    Introspects the table first so it only inserts columns that actually exist,
    making it resilient to WinRx schema variations across versions.
    Returns the new row ID, or None on failure.
    """
    if not HAS_PYODBC:
        return None
    try:
        pages = _count_pages(file_path)
    except Exception:
        pages = 1
    import datetime as _dt
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _conn(config) as cn:
            cols = _winmail_received_columns(cn)

            # Build column/value lists based on what the table actually has
            col_names: list[str] = []
            col_vals:  list = []

            # Required columns — if these are missing the table is unrecognisable
            for col, val in [
                ("entrydate", now),
                ("filename",  file_path),
            ]:
                if col in cols:
                    col_names.append(col)
                    col_vals.append(val)

            # Optional columns — added only when present
            optionals = {
                "name":   sender_name or "FaxBridge",
                "faxnum": sender_fax,
                "pages":  pages,
                "unread": 1,
                "note":   note or "Copied by FaxBridge",
            }
            for col, val in optionals.items():
                if col in cols:
                    col_names.append(col)
                    col_vals.append(val)

            if not col_names:
                logger.warning("insert_received_fax: WINMAIL_RECEIVED has no recognisable columns")
                return None

            placeholders = ", ".join("?" * len(col_names))
            sql_cols     = ", ".join(col_names)

            # Try OUTPUT INSERTED.ID first (SQL Server 2005+); fall back for older versions
            new_id = None
            try:
                cur = cn.cursor()
                cur.execute(
                    f"INSERT INTO dbo.WINMAIL_RECEIVED ({sql_cols}) "
                    f"OUTPUT INSERTED.ID VALUES ({placeholders})",
                    col_vals,
                )
                row = cur.fetchone()
                new_id = row[0] if row else None
            except Exception:
                cur = cn.cursor()
                cur.execute(
                    f"INSERT INTO dbo.WINMAIL_RECEIVED ({sql_cols}) VALUES ({placeholders})",
                    col_vals,
                )
                new_id = None  # Can't retrieve ID without OUTPUT clause

            cn.commit()
            logger.info("WINMAIL_RECEIVED insert: id=%s file=%s", new_id, file_path)
            return new_id
    except Exception as e:
        logger.warning("insert_received_fax: %s", e)
        return None


def _count_pages(file_path: str) -> int:
    """Return page count for a PDF or TIF file."""
    p = file_path.lower()
    if p.endswith(".pdf"):
        try:
            import fitz
            with fitz.open(file_path) as doc:
                return doc.page_count
        except Exception:
            return 1
    if p.endswith((".tif", ".tiff")):
        try:
            from PIL import Image
            img = Image.open(file_path)
            count = 0
            while True:
                count += 1
                img.seek(img.tell() + 1)
        except EOFError:
            pass
        except Exception:
            count = 1
        return count
    return 1


# ── Outgoing fax status ───────────────────────────────────────────────────────

def update_send_status(config, filename_stems, status: str, note: str = "",
                        fax_num: str = "") -> bool:
    """Update the STATUS column in WINMAIL_SENDLOG for a job.

    WinRx writes 'Send in Progress' when it queues a job; call this with
    status='Sent' or status='Failed' after FaxBridge finishes sending.

    Matching order (first hit wins):
      1. FILENAME LIKE each stem in filename_stems
      2. FAXNUM match on the most-recent 'Send in Progress' row (when fax_num given)

    Returns True if at least one row was updated.
    """
    if not HAS_PYODBC:
        return False
    if isinstance(filename_stems, str):
        filename_stems = [filename_stems]
    note_clause = ", Note = ? " if note else ""
    try:
        with _conn(config) as cn:
            cur = cn.cursor()

            # Strategy 1: FILENAME LIKE stem
            for stem in filename_stems:
                if not stem:
                    continue
                like_val = f"%{stem}%"
                params = [status] + ([note] if note else []) + [like_val]
                cur.execute(
                    f"UPDATE dbo.WINMAIL_SENDLOG SET STATUS = ? {note_clause}"
                    f"WHERE FILENAME LIKE ?",
                    params,
                )
                if cur.rowcount:
                    cn.commit()
                    logger.info("WinRx send status → %s matched FILENAME stem '%s' (%d row(s))",
                                status, stem, cur.rowcount)
                    return True

            # Strategy 2: fax number — update only the most-recent 'Send in Progress' row
            fax_digits = "".join(c for c in (fax_num or "") if c.isdigit())
            if fax_digits:
                like_fax = f"%{fax_digits[-10:]}%"  # last 10 digits to handle country-code variants
                params = [status] + ([note] if note else []) + [like_fax]
                cur.execute(
                    f"UPDATE dbo.WINMAIL_SENDLOG SET STATUS = ? {note_clause}"
                    f"WHERE ID = ("
                    f"  SELECT TOP 1 ID FROM dbo.WINMAIL_SENDLOG"
                    f"  WHERE FAXNUM LIKE ? AND STATUS = 'Send in Progress'"
                    f"  ORDER BY EntryDate DESC"
                    f")",
                    params,
                )
                if cur.rowcount:
                    cn.commit()
                    logger.info("WinRx send status → %s matched FAXNUM %s (%d row(s))",
                                status, fax_digits, cur.rowcount)
                    return True

            cn.commit()
            logger.warning("update_send_status: no row matched stems=%s fax=%s",
                           filename_stems, fax_num)
            return False
    except Exception as e:
        logger.warning("update_send_status(%s): %s", filename_stems, e)
        return False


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
