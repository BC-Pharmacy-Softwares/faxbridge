"""Windows Fax & Scan / Printer sender.

Works with any fax printer registered in Windows: Canon, HP, modem-based fax,
or Windows Fax virtual printer.  Uses the same GDI printing path as brother.py
to render and spool the document, then automates the Windows "New Fax" send
dialog that appears when printing to the Windows Fax virtual printer (Fax / WFS).

For vendor-specific fax printers (Canon, etc.) that don't pop a "New Fax"
dialog, the document is simply spooled to the printer; the fax number must be
pre-programmed in the printer's address book or dialled manually.
"""
import logging
import threading
import time
from pathlib import Path
from typing import Callable, Optional

try:
    import win32gui
    import win32con
    import win32api
    IS_WINDOWS = True
except ImportError:
    IS_WINDOWS = False

from outbound.brother import print_file, list_printers, _RESOLUTION_DPI  # reuse GDI renderer

logger = logging.getLogger(__name__)

WFS_DIALOG_TITLE = "New Fax"
DEFAULT_TIMEOUT = 25


# ── Public API ───────────────────────────────────────────────────────────────

def _apply_prefix(fax_number: str, prefix: str) -> str:
    """Prepend a dial prefix (e.g. '9,1') to the fax number if set."""
    prefix = (prefix or "").strip()
    if not prefix:
        return fax_number
    return prefix + fax_number


def send(file_path: str, fax_number: str, printer_name: str, resolution: str = "standard",
         dial_prefix: str = "") -> None:
    """Print file to the Windows fax printer and auto-fill the send dialog.

    For Windows Fax & Scan (virtual "Fax" printer), the system shows a
    "New Fax" window; we find it and fill the recipient automatically.
    For other fax printers the spool job is sent directly.
    """
    if not IS_WINDOWS:
        raise RuntimeError("Windows Fax & Scan requires Windows (pywin32)")

    logger.info("WinFax: spooling %s → printer '%s' (%s)", Path(file_path).name, printer_name, resolution)
    print_file(file_path, printer_name, resolution=resolution)

    # Try to fill the Windows Fax "New Fax" dialog if it appears.
    hwnd = _wait_for_window(WFS_DIALOG_TITLE, timeout=DEFAULT_TIMEOUT)
    if hwnd:
        dialled = _apply_prefix(fax_number, dial_prefix)
        logger.info("WinFax: found 'New Fax' dialog — filling recipient %s", dialled)
        _fill_recipient(hwnd, dialled)
        time.sleep(0.4)
        _click_send(hwnd)
    else:
        logger.info(
            "WinFax: 'New Fax' dialog did not appear (non-WFS printer) — "
            "document spooled, fax number must be handled by printer."
        )


# ── Windows Fax dialog automation ────────────────────────────────────────────

def _wait_for_window(title: str, timeout: int) -> Optional[int]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = win32gui.FindWindow(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.3)
    return None


def _fill_recipient(hwnd: int, fax_number: str) -> None:
    """Fill the 'To:' / recipient field in the Windows New Fax dialog."""
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.3)

    # Windows Fax "New Fax" dialog has a ComboBoxEx / Edit child for the
    # recipient.  Walk children to find the first Edit or ComboBox control.
    edit = _find_child_class(hwnd, ("ComboBoxEx32", "ComboBox", "Edit"))
    if edit:
        # For ComboBoxEx/ComboBox, the actual text goes into the inner Edit
        inner = win32gui.FindWindowEx(edit, 0, "Edit", None)
        target = inner if inner else edit
        win32gui.SendMessage(target, win32con.WM_SETTEXT, 0, fax_number)
        logger.debug("WinFax: filled To field via WM_SETTEXT on %s", target)
        return

    # Fallback: keyboard — Tab to the first field and type the number
    _send_keys_number(hwnd, fax_number)


def _click_send(hwnd: int) -> None:
    """Click the Send button in the Windows New Fax dialog."""
    buttons: list[int] = []

    def _enum(h, _):
        cls = win32gui.GetClassName(h)
        if cls.lower() == "button":
            txt = win32gui.GetWindowText(h).strip().lower()
            if txt in ("send", "&send"):
                buttons.append(h)

    win32gui.EnumChildWindows(hwnd, _enum, None)

    if buttons:
        win32gui.SendMessage(buttons[0], win32con.BM_CLICK, 0, 0)
        logger.debug("WinFax: clicked Send button via BM_CLICK")
        return

    # Fallback: Alt+S (Send shortcut in Windows Fax)
    win32api.keybd_event(0x12, 0, 0, 0)         # Alt down
    win32api.keybd_event(ord('S'), 0, 0, 0)     # S down
    win32api.keybd_event(ord('S'), 0, 0x0002, 0)
    win32api.keybd_event(0x12, 0, 0x0002, 0)    # Alt up
    logger.debug("WinFax: sent Alt+S to trigger Send")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _find_child_class(parent: int, class_names: tuple) -> Optional[int]:
    result: list[int] = []

    def _enum(hwnd, _):
        if not result:
            cls = win32gui.GetClassName(hwnd)
            if cls in class_names:
                result.append(hwnd)

    win32gui.EnumChildWindows(parent, _enum, None)
    return result[0] if result else None


class WinFaxSender:
    """Sender object for the 'Printer' outbound method.

    Wraps the module-level send() in a thread so callers get an on_done callback.
    """

    def __init__(self, config):
        self.config = config

    def send(
        self,
        to_name: str,
        to_fax: str,
        file_path: str = "",
        on_done: Optional[Callable[[bool, str], None]] = None,
        **_kwargs,
    ) -> None:
        printer = self.config.printer_name or "Fax"
        resolution = getattr(self.config, "fax_resolution", "standard")

        prefix = getattr(self.config, "fax_dial_prefix", "")

        def _run():
            try:
                send(file_path, to_fax, printer, resolution, dial_prefix=prefix)
                if on_done:
                    on_done(True, f"Sent via printer '{printer}'")
            except Exception as exc:
                logger.exception("WinFaxSender error")
                if on_done:
                    on_done(False, str(exc))

        threading.Thread(target=_run, daemon=True).start()


def _send_keys_number(hwnd: int, fax_number: str) -> None:
    win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    win32api.keybd_event(0x09, 0, 0, 0)     # Tab
    win32api.keybd_event(0x09, 0, 0x0002, 0)
    time.sleep(0.1)
    win32api.keybd_event(0x11, 0, 0, 0)     # Ctrl
    win32api.keybd_event(0x41, 0, 0, 0)     # A
    win32api.keybd_event(0x41, 0, 0x0002, 0)
    win32api.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(0.05)
    for ch in fax_number:
        if ch.isdigit():
            vk = ord(ch)
            win32api.keybd_event(vk, 0, 0, 0)
            win32api.keybd_event(vk, 0, 0x0002, 0)
            time.sleep(0.03)
    logger.debug("WinFax: typed fax number via keyboard fallback")
