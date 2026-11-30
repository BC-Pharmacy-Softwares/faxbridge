"""Brother PC-FAX v.3.2 printer automation for Windows.

Flow:
  1. print_file()   – renders the PDF/TIF via GDI and sends to the Brother printer
  2. fill_dialog()  – waits for the Brother PC-FAX dialog, fills the fax number, clicks Start

ShellExecute "print" is NOT used because it fails with SE_ERR_NOASSOC (31) on
machines where no PDF viewer is registered for the print verb. Instead we render
pages with PyMuPDF and draw them to the printer DC via PIL.ImageWin.Dib.

Dialog automation strategy (applied in order, first success wins):
  1. Windows UI Automation via comtypes IUIAutomation COM — the modern accessibility
     API; works with custom-skinned controls that expose a UIA provider. Attempts
     ValuePattern on the input field and InvokePattern on buttons.
  2. uiautomation package (yinkaisheng) — high-level Python wrapper over UIA;
     tries ControlFromHandle → EditControl / ButtonControl by name.
  3. pywinauto (uia backend) — connect by title, type_keys on best-match edit.
  4. SendInput + coordinate focus — click the number field at known screen coords,
     clear it, then inject each digit as hardware-level Unicode via ctypes SendInput
     (more reliable than keybd_event for custom controls).
  5. Keypad coordinate clicks — simulate the on-screen numeric keypad by absolute
     screen position (the original fallback; always available).
"""
import ctypes
import ctypes.wintypes
import logging
import time
from abc import ABC, abstractmethod
from pathlib import Path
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


# ── Generic fax-dialog automator interface ───────────────────────────────────

class FaxDialogAutomator(ABC):
    """Abstract base class for vendor-specific fax dialog automation.

    Implement one concrete subclass per fax software (Brother, Canon, HP,
    Windows Fax) and register it in ``outbound/registry.py`` keyed by a
    substring of the printer name.

    Example::

        class BrotherAutomator(FaxDialogAutomator):
            dialog_title = "Brother PC-FAX"

            def fill(self, fax_number: str, timeout: int = 20) -> bool:
                return fill_dialog(fax_number, timeout)

    FaxBridge selects the automator at send-time::

        automator = get_automator(printer_name)   # from registry
        automator.fill(fax_number)
    """

    #: Override with the exact window title the vendor dialog shows.
    dialog_title: str = ""
    #: Override with the Win32 window class name if title matching is ambiguous.
    dialog_class: str = ""

    @abstractmethod
    def fill(self, fax_number: str, timeout: int = 20) -> bool:
        """Locate the vendor dialog, enter *fax_number*, and start the send.

        Args:
            fax_number: E.164 or local format; may include ``+``, ``-``, spaces.
            timeout: Seconds to wait for the dialog to appear.

        Returns:
            ``True`` on success.

        Raises:
            TimeoutError: Dialog did not appear within *timeout* seconds.
            RuntimeError: Unsupported platform, or the send failed.
        """

    # ── Shared Windows helpers ────────────────────────────────────────────────

    @staticmethod
    def wait_for_window(title: str, timeout: int,
                        class_name: Optional[str] = None) -> Optional[int]:
        """Poll FindWindow until the dialog appears. Returns hwnd or None."""
        if not IS_WINDOWS:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            hwnd = win32gui.FindWindow(class_name, title)
            if hwnd:
                return hwnd
            time.sleep(0.3)
        return None

    @staticmethod
    def acquire_focus(hwnd: int) -> None:
        """Best-effort: bring *hwnd* to foreground with thread-input attachment."""
        if not IS_WINDOWS:
            return
        try:
            current_tid = ctypes.windll.kernel32.GetCurrentThreadId()
            target_tid = ctypes.c_ulong(0)
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
            target_tid_val = ctypes.windll.user32.GetWindowThreadProcessId(
                hwnd, ctypes.byref(ctypes.c_ulong(0))
            )
            # AllowSetForegroundWindow(ASFW_ANY = 0xFFFFFFFF)
            ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
            attached = ctypes.windll.user32.AttachThreadInput(
                current_tid, target_tid_val, True
            )
            try:
                ctypes.windll.user32.BringWindowToTop(hwnd)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                ctypes.windll.user32.SetFocus(hwnd)
            finally:
                if attached:
                    ctypes.windll.user32.AttachThreadInput(
                        current_tid, target_tid_val, False
                    )
        except Exception as exc:
            logger.debug("acquire_focus (ctypes): %s", exc)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass


# ── Public API ───────────────────────────────────────────────────────────────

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


_RESOLUTION_DPI = {
    "standard": 200,
    "fine": 300,
    "superfine": 400,
}


def print_file(file_path: str, printer_name: str, resolution: str = "standard") -> None:
    """Render a document and send it to the named printer via GDI.

    Uses PyMuPDF to rasterise PDF pages and PIL.ImageWin.Dib to draw them
    directly to a printer DC.  This avoids ShellExecute, which requires a
    registered PDF viewer and fails with error 31 when none is installed.
    """
    _require_windows()

    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    available = list_printers()
    if available and printer_name not in available:
        names = ", ".join(f'"{n}"' for n in available[:6])
        raise RuntimeError(
            f"Printer '{printer_name}' not found.\n"
            f"Available printers: {names}\n\n"
            "Update the Printer Name in Settings → Outbound."
        )

    dpi = _RESOLUTION_DPI.get(resolution, 200)
    images = _render_pages(file_path, dpi=dpi)
    if not images:
        raise ValueError(f"No pages rendered from: {file_path}")

    _gdi_print(printer_name, images, p.name)
    logger.info("Sent %d page(s) from %s to '%s'", len(images), p.name, printer_name)


# ── Rendering ─────────────────────────────────────────────────────────────────

def _render_pages(file_path: str, dpi: int = 200):
    """Return a list of PIL RGB Images, one per page, at the requested DPI."""
    from PIL import Image

    suffix = Path(file_path).suffix.lower()

    if suffix in ('.tif', '.tiff'):
        img = Image.open(file_path)
        pages = []
        for i in range(getattr(img, 'n_frames', 1)):
            img.seek(i)
            pages.append(img.copy().convert('RGB'))
        return pages

    try:
        import fitz
    except ImportError:
        raise RuntimeError(
            "PyMuPDF is required to print PDF files via Brother PC-FAX.\n"
            "Install it with:  pip install PyMuPDF"
        )

    doc = fitz.open(file_path)
    scale = dpi / 72.0
    mat = fitz.Matrix(scale, scale)
    pages = []
    import io
    for page in doc:
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csGRAY)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        pages.append(img.convert('RGB'))
    doc.close()
    return pages


# ── GDI printing ──────────────────────────────────────────────────────────────

def _gdi_print(printer_name: str, images, job_name: str) -> None:
    """Draw PIL Images to a printer DC using PIL.ImageWin.Dib."""
    from PIL import Image, ImageWin
    import win32ui
    import win32con as _con

    hDC = win32ui.CreateDC()
    hDC.CreatePrinterDC(printer_name)

    pw = hDC.GetDeviceCaps(_con.HORZRES)
    ph = hDC.GetDeviceCaps(_con.VERTRES)
    hdc_handle = hDC.GetHandleOutput()

    hDC.StartDoc(job_name)
    try:
        for img in images:
            resized = img.convert('RGB').resize((pw, ph), Image.LANCZOS)
            dib = ImageWin.Dib(resized)
            hDC.StartPage()
            dib.draw(hdc_handle, (0, 0, pw, ph))
            hDC.EndPage()
    finally:
        hDC.EndDoc()
        hDC.DeleteDC()


# ── Dialog automation ─────────────────────────────────────────────────────────

def fill_dialog(fax_number: str, timeout: int = DEFAULT_TIMEOUT) -> bool:
    """Wait for the Brother PC-FAX dialog, enter the fax number, and send.

    Brother PC-FAX uses a **custom-rendered** UI (dark skin, owner-draw
    controls) that ignores ``WM_SETTEXT`` and ``BM_CLICK``.  This function
    tries five strategies in order and returns on the first success:

    1. **UIA / comtypes** — IUIAutomation COM; finds controls via accessibility
       tree and uses ValuePattern / InvokePattern.
    2. **uiautomation package** — Python wrapper over UIA; tries named
       ButtonControl / EditControl lookups.
    3. **pywinauto (uia backend)** — connects by window title, uses
       ``type_keys`` on best-matching edit control.
    4. **SendInput + field focus** — clicks the number field at known screen
       coordinates to give it focus, clears the field, then injects each digit
       as a hardware Unicode keystroke via ``ctypes.windll.user32.SendInput``.
       More reliable than ``keybd_event`` because SendInput is processed at
       the hardware-input level and cannot be blocked by ``UIPI``-exempt apps.
    5. **Keypad coordinate clicks** — simulates clicking the on-screen numeric
       keypad buttons using absolute screen positions; ultimate fallback that
       works even when no accessibility API is available.

    Args:
        fax_number: Destination fax number (digits, +, -, spaces).
        timeout:    Seconds to wait for the dialog before raising TimeoutError.

    Returns:
        ``True`` on success.

    Raises:
        TimeoutError: Dialog did not appear within *timeout* seconds.
        RuntimeError: Every strategy failed.
    """
    _require_windows()

    hwnd = _wait_for_window(DIALOG_TITLE, timeout)
    if not hwnd:
        raise TimeoutError(
            f"'{DIALOG_TITLE}' dialog did not appear within {timeout} seconds"
        )

    # Give the dialog time to fully render before interacting
    time.sleep(1.5)
    _acquire_focus(hwnd)
    time.sleep(0.5)

    # Always dump child window tree first — appears in faxbridge.log and helps
    # diagnose which controls Brother exposes on this machine.
    _dump_children(hwnd)

    strategies = [
        ("UIA/comtypes",      lambda: _fill_uia(hwnd, fax_number)),
        ("uiautomation",      lambda: _fill_uiautomation_pkg(hwnd, fax_number)),
        ("pywinauto",         lambda: _fill_pywinauto(fax_number)),
        # Position-based HWND: finds each keypad button by where it sits inside
        # the dialog rect, then clicks it via WM_LBUTTONDOWN/UP — no screen
        # coordinates, no DPI sensitivity.
        ("keypad HWND",       lambda: _fill_keypad_hwnd(hwnd, fax_number)),
        # Coordinate fallback for when Brother exposes no child HWNDs at all.
        ("keypad coords",     lambda: _fill_keypad_coords(hwnd, fax_number)),
        ("SendInput",         lambda: _fill_sendinput(hwnd, fax_number)),
    ]
    for name, fn in strategies:
        try:
            if fn():
                logger.info("fill_dialog: succeeded via %s → %s", name, fax_number)
                # Wait for dialog to close (confirms fax was sent or queued)
                _wait_for_window_close(DIALOG_TITLE, timeout=120)
                return True
        except Exception as exc:
            logger.debug("fill_dialog: %s failed: %s", name, exc)

    # All automation failed — the dialog is open and the user must send manually.
    # Wait up to 3 minutes for the user to complete (or cancel) the send.
    logger.warning(
        "fill_dialog: all automation strategies failed for '%s'. "
        "Waiting up to 3 minutes for the user to send manually…",
        fax_number,
    )
    closed = _wait_for_window_close(DIALOG_TITLE, timeout=180)
    if closed:
        logger.info("fill_dialog: dialog closed by user — treating as sent")
        return True
    raise RuntimeError(
        "Brother PC-FAX dialog was not completed within 3 minutes. "
        "If you sent the fax manually, restart FaxBridge and check the Sent folder."
    )


# ── Strategy 1: UIA via comtypes ──────────────────────────────────────────────

# IUIAutomation CLSID / IID (available on Windows 7+, no extra install needed)
_CLSID_CUIAutomation = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
_IID_IUIAutomation  = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"

# UIA control-type IDs
_UIA_EditControlTypeId   = 50004
_UIA_ButtonControlTypeId = 50000

# UIA pattern IDs
_UIA_ValuePatternId   = 10002
_UIA_InvokePatternId  = 10000


def _fill_uia(hwnd: int, fax_number: str) -> bool:
    """UIA/comtypes strategy: use IUIAutomation COM to manipulate the dialog.

    Works even with custom-rendered controls as long as Brother's accessibility
    provider exposes ValuePattern on the input field and InvokePattern on buttons.
    Falls back gracefully when the accessibility tree is thin.
    """
    try:
        import comtypes
        import comtypes.client
    except ImportError:
        return False

    try:
        uia = comtypes.client.CreateObject(
            _CLSID_CUIAutomation, interface=None
        )
        # Retrieve the IUIAutomation interface pointer via QueryInterface
        from comtypes import GUID, IUnknown
        iid = GUID(_IID_IUIAutomation)
        uia = uia.QueryInterface(comtypes.gen.UIAutomationClient.IUIAutomation)
    except Exception:
        # Fallback: use the simpler GetElementFromHandle path via windll
        # (requires Windows 8+ UIAutomationCore.dll registered)
        return _fill_uia_via_windll(hwnd, fax_number)

    try:
        root = uia.ElementFromHandle(hwnd)
    except Exception:
        return False

    digits_only = "".join(ch for ch in fax_number if ch.isdigit() or ch in "+-# ")

    # Try to find an edit/value control for the number field
    try:
        cond_edit = uia.CreatePropertyCondition(
            30003,  # UIA_ControlTypePropertyId
            _UIA_EditControlTypeId
        )
        edit_el = root.FindFirst(0x4, cond_edit)  # TreeScope_Subtree = 4
        if edit_el:
            vp = edit_el.GetCurrentPattern(_UIA_ValuePatternId)
            if vp:
                vp.SetValue(digits_only)
                logger.debug("UIA: set value on EditControl")
    except Exception as exc:
        logger.debug("UIA: edit/value pattern failed: %s", exc)

    # Click "Add Send Address" button
    _uia_invoke_button(uia, root, ["add send address", "add send", "add address"],
                       hwnd, (0.17, 0.57))
    time.sleep(0.5)
    # Click "Start" button
    _uia_invoke_button(uia, root, ["start"], hwnd, (0.87, 0.91))
    return True


def _uia_invoke_button(uia, root, name_fragments: list, hwnd: int,
                       fallback_pct: tuple) -> None:
    """Find a button whose name contains any of *name_fragments* and invoke it."""
    try:
        cond_btn = uia.CreatePropertyCondition(
            30003, _UIA_ButtonControlTypeId
        )
        buttons = root.FindAll(0x4, cond_btn)
        for i in range(buttons.Length):
            el = buttons.GetElement(i)
            name = (el.CurrentName or "").lower()
            if any(f in name for f in name_fragments):
                try:
                    ip = el.GetCurrentPattern(_UIA_InvokePatternId)
                    if ip:
                        ip.Invoke()
                        return
                except Exception:
                    pass
                # Fallback to clicking the element's bounding rectangle centre
                try:
                    r = el.CurrentBoundingRectangle
                    cx = (r.left + r.right) // 2
                    cy = (r.top + r.bottom) // 2
                    _mouse_click(cx, cy)
                    return
                except Exception:
                    pass
    except Exception as exc:
        logger.debug("_uia_invoke_button: %s", exc)

    # Coordinate fallback
    _click_button_coords(hwnd, fallback_pct)


def _fill_uia_via_windll(hwnd: int, fax_number: str) -> bool:
    """Thin UIA path using UIAutomationCore.dll directly (no comtypes gen needed).

    UIAutomationCore.dll exposes ``UiaElementFromHandle`` and
    ``UiaGetPropertyValue``.  This covers Windows 8+ without comtypes type-lib
    generation.  We only use it for button invocation via mouse click on the
    bounding rectangle because pattern access requires the full COM path.
    """
    # We can't do ValuePattern without the full COM path, so just attempt to
    # enter the number via the SendInput fallback and click the buttons via
    # coordinate heuristic.  Return False so the caller continues to the next
    # strategy.
    return False


# ── Strategy 2: uiautomation package (yinkaisheng) ───────────────────────────

def _fill_uiautomation_pkg(hwnd: int, fax_number: str) -> bool:
    """Use the ``uiautomation`` package's high-level UIA wrapper."""
    try:
        import uiautomation as auto  # pip install uiautomation
    except ImportError:
        return False

    try:
        win_ctrl = auto.ControlFromHandle(hwnd)
        if not win_ctrl:
            return False

        digits = "".join(ch for ch in fax_number if ch.isdigit() or ch in "+-# ")

        # Try to find an Edit control somewhere in the hierarchy
        edit = None
        try:
            edit = win_ctrl.EditControl(searchDepth=6)
            if not edit.Exists(0.5, 0):
                edit = None
        except Exception:
            edit = None

        if edit:

            edit.SetFocus()
            time.sleep(0.1)
            # Clear existing content, then type the number
            edit.SendKeys("{Ctrl}a", waitTime=0)
            edit.SendKeys("{Delete}", waitTime=0)
            edit.SendKeys(digits, waitTime=0.05)
            logger.debug("uiautomation: typed number into EditControl")
        else:
            # Number input field: x≈19%, y≈37% of dialog (measured from screenshot)
            rect = win_ctrl.BoundingRectangle
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            field_x = rect.left + int(w * 0.19)
            field_y = rect.top + int(h * 0.37)
            _mouse_click(field_x, field_y)
            time.sleep(0.25)
            auto.SendKeys("{Ctrl}a", waitTime=0)
            auto.SendKeys("{Delete}", waitTime=0)
            auto.SendKeys(digits, waitTime=0.05)
            logger.debug("uiautomation: typed number via coordinate focus + SendKeys")

        time.sleep(0.3)

        # Click "Add Send Address"
        added = _uia_pkg_click_button(win_ctrl,
                                      ["add send address", "add send", "add address"])
        if not added:
            _click_button_coords(hwnd, (0.17, 0.57))
        time.sleep(0.5)

        # Click "Start"
        started = _uia_pkg_click_button(win_ctrl, ["start"])
        if not started:
            _click_button_coords(hwnd, (0.87, 0.91))

        return True
    except Exception as exc:
        logger.debug("_fill_uiautomation_pkg: %s", exc)
        return False


def _uia_pkg_click_button(win_ctrl, name_fragments: list) -> bool:
    """Find and click a ButtonControl whose name contains any of *name_fragments*."""
    try:
        import uiautomation as auto
        for ctrl in win_ctrl.GetChildren():
            name = (ctrl.Name or "").lower()
            if any(f in name for f in name_fragments):
                ctrl.Click()
                return True
        # Deeper search
        for ctrl in win_ctrl.GetChildren():
            for child in ctrl.GetChildren():
                name = (child.Name or "").lower()
                if any(f in name for f in name_fragments):
                    child.Click()
                    return True
    except Exception:
        pass
    return False


# ── Strategy 3: pywinauto (uia backend) ──────────────────────────────────────

def _fill_pywinauto(fax_number: str) -> bool:
    """pywinauto uia-backend strategy."""
    try:
        from pywinauto import Application
        from pywinauto.findwindows import ElementNotFoundError
    except ImportError:
        return False

    try:
        app = Application(backend="uia").connect(
            title=DIALOG_TITLE, timeout=5, found_index=0
        )
        dlg = app.window(title=DIALOG_TITLE)
        dlg.set_focus()
        time.sleep(0.2)

        digits = "".join(ch for ch in fax_number if ch.isdigit() or ch in "+-# ")

        # Try to find an Edit wrapper
        try:
            edit = dlg.child_window(control_type="Edit", found_index=0)
            edit.set_focus()
            edit.select()
            edit.type_keys(digits, with_spaces=True, pause=0.05)
            logger.debug("pywinauto: typed into Edit control")
        except Exception:
            # Number input field: x≈19%, y≈37% of dialog (measured from screenshot)
            rect = dlg.rectangle()
            w = rect.width()
            h = rect.height()
            field_x = int(w * 0.19)
            field_y = int(h * 0.37)
            dlg.click_input(coords=(field_x, field_y))
            time.sleep(0.2)
            dlg.type_keys("^a", pause=0)
            dlg.type_keys("{DEL}", pause=0)
            dlg.type_keys(digits, with_spaces=True, pause=0.05)
            logger.debug("pywinauto: typed via coordinate focus")

        time.sleep(0.3)

        # Click "Add Send Address"
        _pywinauto_click_button(dlg, ["add send address", "add send", "add address"],
                                (0.17, 0.57))
        time.sleep(0.5)

        # Click "Start"
        _pywinauto_click_button(dlg, ["start"], (0.87, 0.91))
        return True

    except Exception as exc:
        logger.debug("_fill_pywinauto: %s", exc)
        return False


def _pywinauto_click_button(dlg, name_fragments: list, fallback_pct: tuple) -> None:
    """Click a child button matching any fragment, or fall back to coordinates."""
    try:
        for wrapper in dlg.children():
            name = (wrapper.window_text() or "").strip().lower()
            if any(f in name for f in name_fragments):
                wrapper.click_input()
                logger.debug("pywinauto: clicked '%s'", wrapper.window_text())
                return
    except Exception:
        pass
    # Coordinate fallback
    try:
        rect = dlg.rectangle()
        w = rect.width()
        h = rect.height()
        dlg.click_input(coords=(int(w * fallback_pct[0]), int(h * fallback_pct[1])))
    except Exception:
        pass


# ── Strategy 4: SendInput + coordinate focus ──────────────────────────────────

# ctypes INPUT structures for SendInput (defined once at module level)
class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx",          ctypes.c_long),
        ("dy",          ctypes.c_long),
        ("mouseData",   ctypes.wintypes.DWORD),
        ("dwFlags",     ctypes.wintypes.DWORD),
        ("time",        ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk",         ctypes.wintypes.WORD),
        ("wScan",       ctypes.wintypes.WORD),
        ("dwFlags",     ctypes.wintypes.DWORD),
        ("time",        ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.wintypes.DWORD), ("_input", _INPUT_UNION)]


_INPUT_KEYBOARD    = 1
_KEYEVENTF_KEYUP   = 0x0002
_KEYEVENTF_UNICODE = 0x0004

# Virtual-key codes used to clear the field before typing
_VK_CTRL   = 0x11
_VK_A      = 0x41
_VK_DELETE = 0x2E


def _sendinput_unicode(char: str) -> None:
    """Send one Unicode character (key-down + key-up) via SendInput."""
    code = ord(char)
    inputs = (_INPUT * 2)()
    inputs[0].type = _INPUT_KEYBOARD
    inputs[0]._input.ki.wScan = code
    inputs[0]._input.ki.dwFlags = _KEYEVENTF_UNICODE
    inputs[1].type = _INPUT_KEYBOARD
    inputs[1]._input.ki.wScan = code
    inputs[1]._input.ki.dwFlags = _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP
    ctypes.windll.user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))


def _sendinput_vk(vk: int, flags_down: int = 0) -> None:
    """Send one virtual-key press and release via SendInput."""
    inputs = (_INPUT * 2)()
    inputs[0].type = _INPUT_KEYBOARD
    inputs[0]._input.ki.wVk = vk
    inputs[0]._input.ki.dwFlags = flags_down
    inputs[1].type = _INPUT_KEYBOARD
    inputs[1]._input.ki.wVk = vk
    inputs[1]._input.ki.dwFlags = _KEYEVENTF_KEYUP
    ctypes.windll.user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))


def _sendinput_ctrl_a() -> None:
    """Inject Ctrl+A via SendInput to select all text in the focused control."""
    inputs = (_INPUT * 4)()
    # Ctrl down
    inputs[0].type = _INPUT_KEYBOARD
    inputs[0]._input.ki.wVk = _VK_CTRL
    # A down
    inputs[1].type = _INPUT_KEYBOARD
    inputs[1]._input.ki.wVk = _VK_A
    # A up
    inputs[2].type = _INPUT_KEYBOARD
    inputs[2]._input.ki.wVk = _VK_A
    inputs[2]._input.ki.dwFlags = _KEYEVENTF_KEYUP
    # Ctrl up
    inputs[3].type = _INPUT_KEYBOARD
    inputs[3]._input.ki.wVk = _VK_CTRL
    inputs[3]._input.ki.dwFlags = _KEYEVENTF_KEYUP
    ctypes.windll.user32.SendInput(4, inputs, ctypes.sizeof(_INPUT))


def _fill_sendinput(hwnd: int, fax_number: str) -> bool:
    """Click the number input field, then inject digits via ctypes SendInput.

    SendInput is processed at the raw-input level (bypasses ``SendMessage``
    routing) and respects ``AllowSetForegroundWindow`` restrictions, making it
    more reliable than ``keybd_event`` for UIPI-exempt apps and custom controls.

    The number field in Brother PC-FAX v3.2 occupies approximately the top-left
    20% × 15% of the dialog client area; this function clicks that region to
    give it focus before injecting keystrokes.
    """
    if not IS_WINDOWS:
        return False

    rect = win32gui.GetWindowRect(hwnd)
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]

    # Number input field: white text box left of the backspace arrow.
    # Measured from Brother PC-FAX v3.2 screenshot: x≈19%, y≈37% of dialog.
    field_x = rect[0] + int(w * 0.19)
    field_y = rect[1] + int(h * 0.37)
    _mouse_click_sendinput(field_x, field_y)
    time.sleep(0.25)
    # Double-click to ensure the field is active and all text selected
    _mouse_click_sendinput(field_x, field_y)
    time.sleep(0.2)

    # Select-all + delete to clear any existing content
    _sendinput_ctrl_a()
    time.sleep(0.08)
    _sendinput_vk(_VK_DELETE)
    time.sleep(0.08)

    # Inject each digit as a Unicode character
    digits = "".join(ch for ch in fax_number if ch.isdigit() or ch in "+#-")
    for ch in digits:
        _sendinput_unicode(ch)
        time.sleep(0.08)

    logger.debug("SendInput: injected %d chars into field at (%.0f%%, 37%%)", len(digits), 19)
    time.sleep(0.4)

    # Click "Add Send Address" — x≈17%, y≈57% of dialog
    _click_button_coords(hwnd, (0.17, 0.57))
    time.sleep(0.6)

    # Click "Start" (green button, bottom-right) — x≈87%, y≈91%
    _click_button_coords(hwnd, (0.87, 0.91))
    return True


def _mouse_click_sendinput(x: int, y: int) -> None:
    """Move cursor and click via SendInput (more reliable than mouse_event)."""
    # Normalize to absolute [0, 65535] coordinates
    screen_w = ctypes.windll.user32.GetSystemMetrics(0)   # SM_CXSCREEN
    screen_h = ctypes.windll.user32.GetSystemMetrics(1)   # SM_CYSCREEN
    abs_x = int(x * 65535 / screen_w)
    abs_y = int(y * 65535 / screen_h)

    # MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE = 0x0001 | 0x8000
    # MOUSEEVENTF_LEFTDOWN = 0x0002
    # MOUSEEVENTF_LEFTUP   = 0x0004
    inputs = (_INPUT * 3)()
    inputs[0]._input.mi.dx = abs_x
    inputs[0]._input.mi.dy = abs_y
    inputs[0]._input.mi.dwFlags = 0x8001   # MOVE | ABSOLUTE
    inputs[1]._input.mi.dwFlags = 0x0002   # LEFTDOWN
    inputs[1]._input.mi.dx = abs_x
    inputs[1]._input.mi.dy = abs_y
    inputs[2]._input.mi.dwFlags = 0x0004   # LEFTUP
    inputs[2]._input.mi.dx = abs_x
    inputs[2]._input.mi.dy = abs_y
    ctypes.windll.user32.SendInput(3, inputs, ctypes.sizeof(_INPUT))


# ── Diagnostic helper ────────────────────────────────────────────────────────

def _dump_children(hwnd: int) -> None:
    """Log every child window of *hwnd* — class, text, and dialog-relative pos.

    Output goes to faxbridge.log at DEBUG level.  Read the log after a failed
    send to understand exactly what controls Brother exposes on this machine.
    """
    if not IS_WINDOWS:
        return
    try:
        dr = win32gui.GetWindowRect(hwnd)
        dw = dr[2] - dr[0] or 1
        dh = dr[3] - dr[1] or 1

        rows: list[str] = []

        def _enum(child, _):
            try:
                cr = win32gui.GetWindowRect(child)
                rx = (cr[0] - dr[0]) / dw
                ry = (cr[1] - dr[1]) / dh
                rw = (cr[2] - cr[0]) / dw
                rh = (cr[3] - cr[1]) / dh
                cls = win32gui.GetClassName(child)
                txt = win32gui.GetWindowText(child)[:40]
                rows.append(
                    f"  hwnd={child:08x} x={rx:.2f} y={ry:.2f} "
                    f"w={rw:.2f} h={rh:.2f} cls={cls!r} txt={txt!r}"
                )
            except Exception:
                pass

        win32gui.EnumChildWindows(hwnd, _enum, None)
        logger.debug("Brother dialog child windows (%d total):", len(rows))
        for r in rows:
            logger.debug(r)
    except Exception as exc:
        logger.debug("_dump_children: %s", exc)


# ── Strategy 4b: position-based HWND keypad clicks ───────────────────────────

# Keypad grid boundaries as fractions of the dialog's width/height.
# Row 0 = "1 2 3", row 1 = "4 5 6", row 2 = "7 8 9", row 3 = "* 0 #".
# Col 0 = left, col 1 = middle, col 2 = right.
# These are intentionally wide so small rendering differences still match.
_KP_ROW_BOUNDS = [(0.60, 0.76), (0.74, 0.86), (0.84, 0.95), (0.93, 1.01)]
_KP_COL_BOUNDS = [(0.28, 0.43), (0.41, 0.56), (0.54, 0.67)]
_KP_GRID = {
    (0, 0): '1', (0, 1): '2', (0, 2): '3',
    (1, 0): '4', (1, 1): '5', (1, 2): '6',
    (2, 0): '7', (2, 1): '8', (2, 2): '9',
    (3, 0): '*', (3, 1): '0', (3, 2): '#',
}

# "Add Send Address" and "Start" button regions (x, y fractions of dialog)
_BTN_ADD_REGION  = (0.00, 0.44, 0.36, 0.65)   # x0, y0, x1, y1
_BTN_START_REGION = (0.70, 0.84, 1.00, 1.00)


def _fill_keypad_hwnd(hwnd: int, fax_number: str) -> bool:
    """Find keypad buttons by geometry and click them via WM_LBUTTONDOWN/UP.

    This strategy never uses screen coordinates.  It maps each child window
    to a keypad cell using its centre position relative to the dialog rect,
    then sends mouse messages directly to those child HWNDs.  Immune to DPI
    scaling, window position, and display resolution.
    """
    if not IS_WINDOWS:
        return False

    digits = [ch for ch in fax_number if ch.isdigit()]
    if not digits:
        return False

    dr = win32gui.GetWindowRect(hwnd)
    dw = dr[2] - dr[0] or 1
    dh = dr[3] - dr[1] or 1

    digit_hwnds: dict[str, int] = {}
    add_send_hwnd: int = 0
    start_hwnd: int = 0

    def _classify(child, _):
        nonlocal add_send_hwnd, start_hwnd
        try:
            cr = win32gui.GetWindowRect(child)
            # Centre of this child as a fraction of the dialog
            cx = ((cr[0] + cr[2]) / 2 - dr[0]) / dw
            cy = ((cr[1] + cr[3]) / 2 - dr[1]) / dh

            # Check keypad grid
            for ri, (ry0, ry1) in enumerate(_KP_ROW_BOUNDS):
                if not (ry0 <= cy <= ry1):
                    continue
                for ci, (rx0, rx1) in enumerate(_KP_COL_BOUNDS):
                    if rx0 <= cx <= rx1:
                        digit = _KP_GRID.get((ri, ci))
                        if digit and digit not in digit_hwnds:
                            digit_hwnds[digit] = child
                            return

            # Check "Add Send Address" button region
            x0, y0, x1, y1 = _BTN_ADD_REGION
            if x0 <= cx <= x1 and y0 <= cy <= y1 and not add_send_hwnd:
                txt = win32gui.GetWindowText(child).lower()
                if "add" in txt or not txt:   # owner-drawn: no text
                    add_send_hwnd = child

            # Check "Start" button region
            x0, y0, x1, y1 = _BTN_START_REGION
            if x0 <= cx <= x1 and y0 <= cy <= y1 and not start_hwnd:
                txt = win32gui.GetWindowText(child).lower()
                if "start" in txt or not txt:
                    start_hwnd = child
        except Exception:
            pass

    try:
        win32gui.EnumChildWindows(hwnd, _classify, None)
    except Exception:
        pass

    logger.debug(
        "keypad HWND: found %d digit buttons, add=%s start=%s",
        len(digit_hwnds), hex(add_send_hwnd) if add_send_hwnd else "none",
        hex(start_hwnd) if start_hwnd else "none",
    )

    if len(digit_hwnds) < 5:
        # Not enough buttons found — coordinate fallback will handle it
        return False

    for ch in digits:
        if ch in digit_hwnds:
            _click_child_hwnd(digit_hwnds[ch])
            time.sleep(0.12)

    time.sleep(0.4)

    if add_send_hwnd:
        _click_child_hwnd(add_send_hwnd)
        logger.debug("keypad HWND: clicked Add Send Address via HWND")
    else:
        _click_button_coords(hwnd, (0.17, 0.57))
        logger.debug("keypad HWND: Add Send Address not found — used coordinates")
    time.sleep(0.6)

    if start_hwnd:
        _click_child_hwnd(start_hwnd)
        logger.debug("keypad HWND: clicked Start via HWND")
    else:
        _click_button_coords(hwnd, (0.87, 0.91))
        logger.debug("keypad HWND: Start not found — used coordinates")

    return True


def _click_child_hwnd(child: int) -> None:
    """Send WM_LBUTTONDOWN + WM_LBUTTONUP to a child window's centre."""
    try:
        cr = win32gui.GetClientRect(child)
        cx = (cr[2] - cr[0]) // 2
        cy = (cr[3] - cr[1]) // 2
        lparam = (cy << 16) | (cx & 0xFFFF)
        win32gui.PostMessage(child, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
        time.sleep(0.05)
        win32gui.PostMessage(child, win32con.WM_LBUTTONUP, 0, lparam)
    except Exception as exc:
        logger.debug("_click_child_hwnd(%08x): %s", child, exc)


# ── Strategy 5: keypad coordinate clicks (original, always available) ─────────

def _fill_keypad_coords(hwnd: int, fax_number: str) -> bool:
    """Enter the fax number by clicking the on-screen keypad buttons.

    Two sub-strategies:
      a. BM_CLICK on child HWNDs whose window text is a single digit.
      b. Absolute screen-coordinate clicks on the known keypad layout
         (fallback for custom-rendered controls with no child HWNDs).

    Positions are expressed as fractions of the dialog's width/height and were
    measured from Brother PC-FAX v3.2 at its default window size.
    """
    digits = [ch for ch in fax_number if ch.isdigit()]
    if not digits:
        logger.warning("fill_dialog: fax_number '%s' contains no dialable digits",
                       fax_number)
        return False

    # Sub-strategy a: BM_CLICK on labelled child buttons
    digit_hwnds: dict[str, int] = {}

    def _enum(hwnd_child, _):
        txt = win32gui.GetWindowText(hwnd_child).strip()
        if txt in "0123456789" and txt not in digit_hwnds:
            digit_hwnds[txt] = hwnd_child

    try:
        win32gui.EnumChildWindows(hwnd, _enum, None)
    except Exception:
        pass

    if len(digit_hwnds) >= 5:
        for ch in digits:
            if ch in digit_hwnds:
                win32gui.SendMessage(digit_hwnds[ch], win32con.BM_CLICK, 0, 0)
                time.sleep(0.09)
        logger.debug("keypad coords: entered number via BM_CLICK on digit buttons")
    else:
        # Sub-strategy b: coordinate clicks on the keypad
        rect = win32gui.GetWindowRect(hwnd)
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        # Keypad layout fractions measured from Brother PC-FAX v3.2 screenshot.
        # Columns: left≈37%, mid≈48%, right≈58%
        # Rows:    row1≈68%, row2≈79%, row3≈90%, row4≈98%
        kp = {
            '1': (0.37, 0.68), '2': (0.48, 0.68), '3': (0.58, 0.68),
            '4': (0.37, 0.79), '5': (0.48, 0.79), '6': (0.58, 0.79),
            '7': (0.37, 0.90), '8': (0.48, 0.90), '9': (0.58, 0.90),
            '*': (0.37, 0.98), '0': (0.48, 0.98), '#': (0.58, 0.98),
        }
        for ch in digits:
            if ch in kp:
                px, py = kp[ch]
                _mouse_click_sendinput(rect[0] + int(w * px), rect[1] + int(h * py))
                time.sleep(0.15)
        logger.debug("keypad coords: entered number via coordinate clicks")

    time.sleep(0.4)

    # Click "Add Send Address" (large button left panel, x≈17%, y≈57%)
    _click_button_sendinput(hwnd, ["add send address", "add send", "add address"], (0.17, 0.57))
    time.sleep(0.6)

    # Click "Start" (green button, bottom-right, x≈87%, y≈91%)
    _click_button_sendinput(hwnd, ["start"], (0.87, 0.91))
    return True


# ── Internal helpers ──────────────────────────────────────────────────────────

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


def _wait_for_window_close(title: str, timeout: int) -> bool:
    """Poll until the named window disappears. Returns True if it closed."""
    if not IS_WINDOWS:
        return True
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = win32gui.FindWindow(None, title)
        if not hwnd:
            return True
        time.sleep(0.5)
    return False


def _acquire_focus(hwnd: int) -> None:
    """Bring *hwnd* to the foreground using AttachThreadInput + SetForegroundWindow.

    ``AttachThreadInput`` is required to reliably move keyboard focus across
    process boundaries; without it, ``SetForegroundWindow`` is a no-op for
    processes other than the one that last received user input.
    """
    try:
        current_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        # GetWindowThreadProcessId returns the thread ID as a return value
        target_tid = ctypes.windll.user32.GetWindowThreadProcessId(
            hwnd, ctypes.byref(ctypes.c_ulong(0))
        )
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY
        attached = False
        if target_tid and target_tid != current_tid:
            attached = bool(
                ctypes.windll.user32.AttachThreadInput(current_tid, target_tid, True)
            )
        try:
            ctypes.windll.user32.BringWindowToTop(hwnd)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            ctypes.windll.user32.SetFocus(hwnd)
        finally:
            if attached:
                ctypes.windll.user32.AttachThreadInput(
                    current_tid, target_tid, False
                )
    except Exception as exc:
        logger.debug("_acquire_focus (ctypes): %s", exc)
    # Always attempt the pywin32 path as well
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _click_button(parent_hwnd: int, texts: list, fallback_pct: tuple) -> None:
    """Click a child button by text match, falling back to a % coordinate."""
    result: list[int] = []

    def _enum(hwnd, _):
        if not result:
            txt = win32gui.GetWindowText(hwnd).strip().lower()
            if any(t in txt for t in texts):
                result.append(hwnd)

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass

    if result:
        win32gui.SendMessage(result[0], win32con.BM_CLICK, 0, 0)
        logger.debug("_click_button: BM_CLICK on '%s'", texts[0])
        return

    _click_button_coords(parent_hwnd, fallback_pct)


def _click_button_coords(parent_hwnd: int, fallback_pct: tuple) -> None:
    """Click at a fractional position within *parent_hwnd*'s bounding rect."""
    rect = win32gui.GetWindowRect(parent_hwnd)
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    x = rect[0] + int(w * fallback_pct[0])
    y = rect[1] + int(h * fallback_pct[1])
    _mouse_click_sendinput(x, y)
    logger.debug("_click_button_coords: clicked at (%d, %d)", x, y)


def _click_button_sendinput(parent_hwnd: int, texts: list, fallback_pct: tuple) -> None:
    """Click a child button by text match, falling back to a SendInput % coordinate."""
    result: list[int] = []

    def _enum(hwnd, _):
        if not result:
            txt = win32gui.GetWindowText(hwnd).strip().lower()
            if any(t in txt for t in texts):
                result.append(hwnd)

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass

    if result:
        win32gui.SendMessage(result[0], win32con.BM_CLICK, 0, 0)
        logger.debug("_click_button_sendinput: BM_CLICK on '%s'", texts[0])
        return

    _click_button_coords(parent_hwnd, fallback_pct)


def _mouse_click(x: int, y: int) -> None:
    """Move the cursor and left-click using the legacy mouse_event API."""
    win32api.SetCursorPos((x, y))
    win32api.mouse_event(0x0002, 0, 0, 0, 0)   # MOUSEEVENTF_LEFTDOWN
    win32api.mouse_event(0x0004, 0, 0, 0, 0)   # MOUSEEVENTF_LEFTUP


def _send_ctrl_a() -> None:
    """Inject Ctrl+A via keybd_event (legacy; prefer _sendinput_ctrl_a)."""
    win32api.keybd_event(0x11, 0, 0, 0)         # Ctrl down
    win32api.keybd_event(0x41, 0, 0, 0)         # A down
    win32api.keybd_event(0x41, 0, 0x0002, 0)    # A up
    win32api.keybd_event(0x11, 0, 0x0002, 0)    # Ctrl up


def _send_vk(vk: int) -> None:
    """Inject a single virtual-key via keybd_event (legacy)."""
    win32api.keybd_event(vk, 0, 0, 0)
    win32api.keybd_event(vk, 0, 0x0002, 0)
    time.sleep(0.03)
