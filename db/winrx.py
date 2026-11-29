import logging
from typing import Optional

try:
    import pyodbc
    HAS_PYODBC = True
except ImportError:
    HAS_PYODBC = False

logger = logging.getLogger(__name__)


def _conn_str(server: str, db: str) -> str:
    return (
        "DRIVER={ODBC Driver 17 for SQL Server};"
        f"SERVER={server};DATABASE={db};Trusted_Connection=yes;"
    )


def search_doctors(server: str, db: str, query: str) -> list[dict]:
    """Search WinRx DOCTOR table by name fragment.

    Returns up to 20 results as [{"id", "name", "fax"}].
    Returns empty list if pyodbc is unavailable or the query fails.
    """
    if not HAS_PYODBC or not server or not query:
        return []

    try:
        with pyodbc.connect(_conn_str(server, db), timeout=5) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT TOP 20
                    DRID, DRSURNAME, DRGIVEN, DRFAX
                FROM DOCTOR
                WHERE (DRSURNAME LIKE ? OR DRGIVEN LIKE ?)
                  AND DRFAX IS NOT NULL
                  AND DRFAX <> ''
                ORDER BY DRSURNAME, DRGIVEN
                """,
                f"%{query}%",
                f"%{query}%",
            )
            results = []
            for row in cur.fetchall():
                name = f"Dr. {(row.DRGIVEN or '').strip()} {(row.DRSURNAME or '').strip()}".strip()
                results.append({
                    "id": row.DRID,
                    "name": name,
                    "fax": (row.DRFAX or "").strip(),
                })
            return results
    except Exception as e:
        logger.warning("Doctor lookup failed: %s", e)
        return []


def test_connection(server: str, db: str) -> tuple[bool, str]:
    """Return (ok, message) for the given connection string."""
    if not HAS_PYODBC:
        return False, "pyodbc is not installed"
    if not server:
        return False, "No server configured"
    try:
        with pyodbc.connect(_conn_str(server, db), timeout=5):
            return True, "Connected successfully"
    except Exception as e:
        return False, str(e)
