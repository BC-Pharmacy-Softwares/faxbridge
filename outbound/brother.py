"""Brother PC-FAX v.3.2 printer automation for Windows.

Flow:
  1. print_file()   – sends the PDF/TIF to the Brother printer via ShellExecute
  2. fill_dialog()  – waits for the Brother PC-FAX dialog, fills the fax number, clicks Start
"""
import logging
import time
from typing import Optional

try:
    import win32gui
    import win32con
    import win32api
    IS_WINDOWS = True
except ImportError:
    IS_WINDOWS = False

logger = logging.getLogger(__name__)

DIALOG_TITLE = "Brother PC-FAX"
DEFAULT_TIMEOUT = 20  # seconds to wait for the dialog


# ── Public API ──────────────────────────────────────────────────────────────

def list_printers() -> list[str]:
    """Return names of all installed Windows printers."""
    if not IS_WINDOWS:
        return []
    try:
        import win32print
        return [p[2] for p in win32print.EnumPrinters(
            win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
    except Exception:
        return []


def print_file(file_path: str, printer_name: str) -> None:
    """Print a file to the named printer (Windows only).

    Sets the named printer as the Windows default temporarily so ShellExecute
    reliably routes to it regardless of file type.
    """
    _require_windows()
    import win32print
    from pathlib import Path

    if not Path(file_path).exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    # Validate printer name
    available = list_printers()
    if available and printer_name not in available:
        names = ", ".join(f'"{p}"' for p in available[:6])
        raise RuntimeError(
            f"Printer '{printer_name}' not found.\n"
            f"Available printers: {names}\n\n"
            f"Update the Printer Name in Settings → Outbound."
        )

    # Temporarily set as default so ShellExecute routes to it
    try:
        old_default = win32print.GetDefaultPrinter()
    except Exception:
        old_default = None

    try:
        win32print.SetDefaultPrinter(printer_name)
        win32api.ShellExecute(0, "print", file_path, None, ".", 0)
        logger.info("Sent %s to printer '%s'", file_path, printer_name)
        time.sleep(1.5)  # give the spooler a moment before restoring default
    finally:
        if old_default:
            try:
                win32print.SetDefaultPrinter(old_default)
            except Exception:
                pass


def fill_dialog(fax_number: str, timeout: int = DEFAULT_TIMEOUT) -> bool:
    """Wait for the Brother PC-FAX dialog, fill the fax number, then click Start.

    Returns True on success. Raises TimeoutError if the dialog does not appear.
    """
    _require_windows()

    hwnd = _wait_for_window(DIALOG_TITLE, timeout)
    if not hwnd:
        raise TimeoutError(
            f"'{DIALOG_TITLE}' dialog did not appear within {timeout} seconds"
        )

    time.sleep(0.5)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.3)

    _fill_fax_number(hwnd, fax_number)
    time.sleep(0.3)
    _click_start(hwnd)

    logger.info("Fax dialog filled: → %s", fax_number)
    return True


# ── Internal helpers ─────────────────────────────────────────────────────────

def _require_windows() -> None:
    if not IS_WINDOWS:
        raise RuntimeError("Brother PC-FAX automation requires Windows (pywin32)")


def _wait_for_window(title: str, timeout: int) -> Optional[int]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = win32gui.FindWindow(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.3)
    return None


def _fill_fax_number(parent_hwnd: int, fax_number: str) -> None:
    # Try the standard Edit control first
    edit = win32gui.FindWindowEx(parent_hwnd, 0, "Edit", None)
    if edit:
        win32gui.SendMessage(edit, win32con.WM_SETTEXT, 0, fax_number)
        logger.debug("Set fax number via WM_SETTEXT on Edit control")
        return

    # Fallback: click on the input area (approx. 28% from left, 44% from top)
    # then Ctrl+A and type the number character by character
    rect = win32gui.GetWindowRect(parent_hwnd)
    dlg_w = rect[2] - rect[0]
    dlg_h = rect[3] - rect[1]
    x = rect[0] + int(dlg_w * 0.28)
    y = rect[1] + int(dlg_h * 0.44)
    _mouse_click(x, y)
    time.sleep(0.15)
    _send_ctrl_a()
    time.sleep(0.1)
    for ch in fax_number:
        if ch.isdigit():
            _send_vk(ord(ch))
        elif ch in "()-+. ":
            pass  # Brother accepts digits only; skip separators
    logger.debug("Set fax number via keyboard fallback")


def _click_start(parent_hwnd: int) -> None:
    # Enumerate child windows looking for a 'Start' button
    buttons: list[int] = []

    def _enum(hwnd, _):
        cls = win32gui.GetClassName(hwnd)
        if cls.lower() in ("button", "bosa_sdm_msword"):
            txt = win32gui.GetWindowText(hwnd)
            if txt.strip().lower() == "start":
                buttons.append(hwnd)

    win32gui.EnumChildWindows(parent_hwnd, _enum, None)

    if buttons:
        win32gui.SendMessage(buttons[0], win32con.BM_CLICK, 0, 0)
        logger.debug("Clicked Start via BM_CLICK")
        return

    # Fallback: click by position (Start is at ~87% x, ~87% y of dialog rect)
    rect = win32gui.GetWindowRect(parent_hwnd)
    dlg_w = rect[2] - rect[0]
    dlg_h = rect[3] - rect[1]
    x = rect[0] + int(dlg_w * 0.87)
    y = rect[1] + int(dlg_h * 0.87)
    _mouse_click(x, y)
    logger.debug("Clicked Start via coordinate fallback (%d, %d)", x, y)


def _mouse_click(x: int, y: int) -> None:
    win32api.SetCursorPos((x, y))
    win32api.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    win32api.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def _send_ctrl_a() -> None:
    win32api.keybd_event(0x11, 0, 0, 0)        # Ctrl down
    win32api.keybd_event(0x41, 0, 0, 0)        # A down
    win32api.keybd_event(0x41, 0, 0x0002, 0)   # A up
    win32api.keybd_event(0x11, 0, 0x0002, 0)   # Ctrl up


def _send_vk(vk: int) -> None:
    win32api.keybd_event(vk, 0, 0, 0)
    win32api.keybd_event(vk, 0, 0x0002, 0)
    time.sleep(0.03)
