from pathlib import Path, PureWindowsPath
from typing import Optional


def resolve_fax_path(filename: str, winrx_fax_folder: str) -> Optional[Path]:
    """Find the file a WINMAIL_RECEIVED FILENAME points to, or None.

    WinRx stores paths relative to its own folder (e.g. 'FAXES\\x.pdf'), which
    sits at or above the WinRx fax folder (e.g. 'Z:/FAXES/Inbound fax' → 'Z:/').
    """
    filename = (filename or "").strip()
    if not filename:
        return None
    win = PureWindowsPath(filename)
    if win.anchor or Path(filename).is_absolute():
        p = Path(filename)
        return p if p.exists() else None
    if not winrx_fax_folder:
        return None
    base = Path(winrx_fax_folder)
    for folder in (base, *base.parents):
        candidate = folder.joinpath(*win.parts)
        if candidate.exists():
            return candidate
    return None


def sender_label(row: dict) -> str:
    """WinRx leaves NAME blank on faxes it imports; fall back to its description."""
    for key in ("NAME", "Note", "FAXNUM"):
        val = str(row.get(key) or "").strip()
        if val:
            return val
    return "New fax"
