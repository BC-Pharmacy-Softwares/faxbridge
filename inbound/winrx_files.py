from pathlib import Path, PureWindowsPath
from typing import Optional


def resolve_fax_path(filename: str, winrx_fax_folder: str,
                     winrx_pdf_folder: str = "") -> Optional[Path]:
    """Find the file a WINMAIL_RECEIVED FILENAME points to, or None.

    WinRx moves imported faxes from its fax folder into its PDF folder and stores
    a relative path such as 'FAXES\\x.pdf'. That path is tried against the PDF
    folder first, then against the fax folder, each walking up parent folders.
    """
    filename = (filename or "").strip()
    if not filename:
        return None
    win = PureWindowsPath(filename)
    if win.anchor or Path(filename).is_absolute():
        p = Path(filename)
        return p if p.exists() else None

    if winrx_pdf_folder:
        pdf = Path(winrx_pdf_folder)
        found = _walk_up(pdf, win.parts)
        if found:
            return found
        candidate = pdf / win.name
        if candidate.exists():
            return candidate

    if winrx_fax_folder:
        return _walk_up(Path(winrx_fax_folder), win.parts)
    return None


def _walk_up(base: Path, parts: tuple) -> Optional[Path]:
    for folder in (base, *base.parents):
        candidate = folder.joinpath(*parts)
        if candidate.exists():
            return candidate
    return None


def sender_label(row: dict) -> str:
    """WinRx leaves NAME blank on faxes it imports; fall back to its description."""
    for key in ("NAME", "Note", "FAXNUM"):
        val = str(row.get(key) or "").strip()
        if val and val.casefold() != "new fax":
            return val
    fax_id = row.get("ID")
    return f"Received fax #{fax_id}" if fax_id is not None else "New fax"
