"""WinRx SQL Server helpers — read-only queries used by inbox and send-log tabs."""
import logging
from pathlib import Path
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


# ── Startup patch ────────────────────────────────────────────────────────────

def patch_null_string_columns(config) -> int:
    """Patch existing WINMAIL_RECEIVED rows that have NULL string columns.

    WinRx casts every string column directly to String without a DBNull guard,
    so any NULL inserted by an older FaxBridge causes an unhandled exception in
    DisplayInbox().  This runs once at startup and is a no-op when nothing needs
    fixing.  Returns the number of rows updated.
    """
    if not HAS_PYODBC:
        return 0
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            # Only touch columns that actually exist in this installation's table
            cur.execute("SELECT TOP 0 * FROM dbo.WINMAIL_RECEIVED")
            cols = {d[0].lower() for d in cur.description}

            sets = []
            if "guid"          in cols: sets.append("Guid          = ISNULL(Guid,          CAST(NEWID() AS varchar(36)))")
            if "srfaxid"       in cols: sets.append("SRFaxID       = ISNULL(SRFaxID,       '')")
            if "srfaxfilename" in cols: sets.append("SRFaxFileName = ISNULL(SRFaxFileName, '')")
            if "faxphn"        in cols: sets.append("FaxPHN        = ISNULL(FaxPHN,        '')")
            if "message"       in cols: sets.append("Message       = ISNULL(Message,       '')")
            if "name"          in cols: sets.append("NAME          = ISNULL(NAME,          '')")
            if "faxnum"        in cols: sets.append("FAXNUM        = ISNULL(FAXNUM,        '')")
            if "note"          in cols: sets.append("Note          = ISNULL(Note,          '')")
            if "pages"         in cols: sets.append("PAGES         = ISNULL(PAGES,         0)")

            if not sets:
                return 0

            where_parts = [s.split("=")[0].strip() + " IS NULL" for s in sets]
            sql = (
                f"UPDATE dbo.WINMAIL_RECEIVED SET {', '.join(sets)} "
                f"WHERE {' OR '.join(where_parts)}"
            )
            cur.execute(sql)
            rows = cur.rowcount
            cn.commit()
            if rows:
                logger.info("patch_null_string_columns: fixed %d row(s) in WINMAIL_RECEIVED", rows)
            return rows
    except Exception as e:
        logger.warning("patch_null_string_columns: %s", e)
        return 0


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


IN_PROGRESS = "Send in Progress"   # what WinRx writes when it queues a fax


def _first_col(cols: list[str], pred) -> Optional[str]:
    return next((c for c in cols if pred(c.upper())), None)


def _send_log_schema(cur) -> dict:
    """Work out which WINMAIL_SENDLOG columns hold what.

    WinRx versions differ: the status text ('Send in Progress', 'Email', ...)
    may live in a column that isn't named STATUS, so it is found by content.
    """
    t = "WINMAIL_SENDLOG"
    cols = _table_columns(cur, t)

    identity = None
    try:
        cur.execute("SELECT name FROM sys.identity_columns WHERE object_id = OBJECT_ID(?)", f"dbo.{t}")
        row = cur.fetchone()
        identity = row[0] if row and row[0] in cols else None
    except Exception as e:
        logger.debug("identity lookup failed: %s", e)

    status = _first_col(cols, lambda u: "STATUS" in u)
    if not status:
        for c in cols:
            try:
                cur.execute(f"SELECT TOP 1 1 FROM dbo.{t} WHERE CAST([{c}] AS NVARCHAR(200)) "
                            f"IN (N'{IN_PROGRESS}', N'Email')")
                if cur.fetchone():
                    status = c
                    break
            except Exception:
                continue  # binary/incompatible column types

    status_values: list[str] = []
    if status:
        try:
            cur.execute(f"SELECT TOP 25 CAST([{status}] AS NVARCHAR(200)) AS v, COUNT(*) AS n "
                        f"FROM dbo.{t} GROUP BY CAST([{status}] AS NVARCHAR(200)) ORDER BY n DESC")
            status_values = [str(r[0]) for r in cur.fetchall() if r[0] is not None]
        except Exception as e:
            logger.debug("status values lookup failed: %s", e)

    send_id = (_first_col(cols, lambda u: u == "SENDID") or identity
               or _first_col(cols, lambda u: u == "ID"))
    schema = {
        "columns": cols,
        "order": identity or send_id or _newest_first_column(cur, t, cols),
        "send_id": send_id,
        "status": status,
        "status_values": status_values,
        "fax": _first_col(cols, lambda u: "FAX" in u and "SRFAX" not in u and "PHN" not in u),
        "file": _first_col(cols, lambda u: "FILE" in u and "SRFAX" not in u),
        "note": _first_col(cols, lambda u: u in ("NOTE", "NOTES")),
    }
    logger.info("WINMAIL_SENDLOG layout: %s", {k: v for k, v in schema.items() if k != "columns"})
    logger.info("WINMAIL_SENDLOG columns: %s", ", ".join(cols))
    return schema


def get_send_log(config, limit: int = 200) -> tuple[list[str], list[dict], dict]:
    """Return (column names, rows, layout) from WINMAIL_SENDLOG, newest first.

    Raises on connection or query errors so the caller can show them.
    """
    if not HAS_PYODBC:
        raise RuntimeError("pyodbc is not installed")
    with _conn(config) as cn:
        cur = cn.cursor()
        schema = _send_log_schema(cur)
        cur.execute(f"SELECT TOP {int(limit)} * FROM dbo.WINMAIL_SENDLOG "
                    f"ORDER BY [{schema['order']}] DESC")
        names = [d[0] for d in cur.description]
        return names, [dict(zip(names, row)) for row in cur.fetchall()], schema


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
        file_size = Path(file_path).stat().st_size
    except OSError:
        file_size = 0
    if file_size < 1024:
        logger.warning("insert_received_fax: skipping corrupt/empty file (%d bytes): %s", file_size, file_path)
        return None
    try:
        pages = _count_pages(file_path)
    except Exception:
        pages = 1
    import datetime as _dt
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM dbo.WINMAIL_RECEIVED WHERE FILENAME = ?", [file_path]
            )
            if cur.fetchone()[0] > 0:
                logger.warning("insert_received_fax: duplicate filename skipped: %s", file_path)
                return None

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
            import uuid as _uuid
            optionals = {
                "name":          sender_name or "FaxBridge",
                "faxnum":        sender_fax,
                "pages":         pages,
                "unread":        1,
                "note":          note or "Copied by FaxBridge",
                # Columns WinRx always reads back as String — must not be NULL
                "guid":          str(_uuid.uuid4()),
                "srfaxid":       "",
                "srfaxfilename": "",
                "faxphn":        "",
                "message":       "",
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

def _digits(s) -> str:
    return "".join(ch for ch in str(s or "") if ch.isdigit())


def _same_fax(a, b) -> bool:
    da, db_ = _digits(a)[-10:], _digits(b)[-10:]
    return bool(da) and da == db_


def update_send_status(config, send_id: str, status: str, note: str = "",
                       fax_num: str = "", stems: tuple = (), *, exact_id: bool = False) -> bool:
    """Set WinRx's status for one fax in WINMAIL_SENDLOG (e.g. 'Sent' or 'Failed').

    The row is found by Send ID (the number WinRx puts in the job file name,
    e.g. 1136faxfile.xml → 1136). If that isn't available, the newest
    'Send in Progress' row with the same file name or fax number is used.
    Folder reconciliation uses exact_id to require a Send ID match.
    A failed row can return to Send in Progress for a retry matched by ID,
    or become Sent after delivery. Known fax numbers must match.

    Returns True if the matching row already has the requested status or was updated.
    """
    if not HAS_PYODBC:
        return False
    try:
        with _conn(config) as cn:
            cur = cn.cursor()
            s = _send_log_schema(cur)
            st_col, key_col = s["status"], s["send_id"] or s["order"]
            if not st_col:
                logger.warning("update_send_status: could not find WinRx's status column in "
                               "WINMAIL_SENDLOG (columns: %s)", ", ".join(s["columns"]))
                return False

            select = (f"SELECT [{key_col}], CAST([{st_col}] AS NVARCHAR(200))"
                      + (f", [{s['fax']}]" if s["fax"] else ", NULL")
                      + " FROM dbo.WINMAIL_SENDLOG")
            in_progress = f"CAST([{st_col}] AS NVARCHAR(200)) = N'{IN_PROGRESS}'"
            row, how = None, ""

            sid = _digits(send_id)
            if sid and s["send_id"]:
                cur.execute(f"{select} WHERE [{s['send_id']}] = ?", int(sid))
                row, how = cur.fetchone(), f"Send ID {sid}"
            matched_id = row is not None
            if row is None and not exact_id and s["file"]:
                for stem in [x for x in stems if x]:
                    cur.execute(f"{select} WHERE {in_progress} AND CAST([{s['file']}] AS NVARCHAR(400)) "
                                f"LIKE ? ORDER BY [{s['order']}] DESC", f"%{stem}%")
                    row = cur.fetchone()
                    if row:
                        how = f"file name '{stem}'"
                        break
            if row is None and not exact_id and s["fax"] and fax_num:
                cur.execute(f"{select} WHERE {in_progress} ORDER BY [{s['order']}] DESC")
                row = next((r for r in cur.fetchmany(50) if _same_fax(r[2], fax_num)), None)
                how = f"fax number {fax_num}"

            if row is None:
                logger.warning("update_send_status: no WinRx row found (send_id=%s, fax=%s, stems=%s)",
                               send_id, fax_num, stems)
                return False
            key, current, row_fax = row
            cur_status = (current or "").strip()
            if fax_num and row_fax and not _same_fax(row_fax, fax_num):
                logger.warning("update_send_status: %s has fax %s but the job was sent to %s — "
                               "left unchanged", how, row_fax, fax_num)
                return False

            if cur_status == status:
                return True
            correcting = cur_status == "Failed" and (
                status == "Sent" or (status == IN_PROGRESS and matched_id)
            )
            if cur_status != IN_PROGRESS and not correcting:
                logger.info("update_send_status: %s already shows '%s'", how, current)
                return False

            sets, params = [f"[{st_col}] = ?"], [status]
            if (note or correcting) and s["note"]:
                sets.append(f"[{s['note']}] = ?")
                params.append((note or "")[:200])
            cur.execute(f"UPDATE dbo.WINMAIL_SENDLOG SET {', '.join(sets)} WHERE [{key_col}] = ? "
                        f"AND CAST([{st_col}] AS NVARCHAR(200)) = ?",
                        params + [key, current])
            cn.commit()
            logger.info("WinRx status → '%s' for %s (%s = %s)", status, how, key_col, key)
            return cur.rowcount > 0
    except Exception as e:
        logger.warning("update_send_status(send_id=%s): %s", send_id, e)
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
