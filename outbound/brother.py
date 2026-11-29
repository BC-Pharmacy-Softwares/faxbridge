"""Brother PC-FAX v.3.2 printer automation for Windows.

Flow:
  1. print_file()   – renders the PDF/TIF via GDI and sends to the Brother printer
  2. fill_dialog()  – waits for the Brother PC-FAX dialog, fills the fax number, clicks Start

ShellExecute "print" is NOT used because it fails with SE_ERR_NOASSOC (31) on
machines where no PDF viewer is registered for the print verb. Instead we render
pages with PyMuPDF and draw them to the printer DC via PIL.ImageWin.Dib.
"""
import logging
import time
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


# ── Rendering ────────────────────────────────────────────────────────────────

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


# ── GDI printing ─────────────────────────────────────────────────────────────

def _gdi_print(printer_name: str, images, job_name: str) -> None:
    """Draw PIL Images to a printer DC using PIL.ImageWin.Dib."""
    from PIL import Image, ImageWin
    import win32ui
    import win32con

    hDC = win32ui.CreateDC()
    hDC.CreatePrinterDC(printer_name)

    pw = hDC.GetDeviceCaps(win32con.HORZRES)
    ph = hDC.GetDeviceCaps(win32con.VERTRES)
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


def fill_dialog(fax_number: str, timeout: int = DEFAULT_TIMEOUT) -> bool:
    """Wait for the Brother PC-FAX dialog, fill the fax number, then send.

    Brother PC-FAX flow:
      1. Type fax number in the input field (top-left of dialog)
      2. Click "Add Send Address" to register the recipient
      3. Click "Start" to send

    Returns True on success. Raises TimeoutError if the dialog does not appear.
    """
    _require_windows()

    hwnd = _wait_for_window(DIALOG_TITLE, timeout)
    if not hwnd:
        raise TimeoutError(
            f"'{DIALOG_TITLE}' dialog did not appear within {timeout} seconds"
        )

    time.sleep(0.6)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.4)

    # Step 1: type the fax number into the input field
    _type_fax_number(hwnd, fax_number)
    time.sleep(0.4)

    # Step 2: click "Add Send Address" to register the recipient
    _click_add_send_address(hwnd)
    time.sleep(0.5)

    # Step 3: click Start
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


def _type_fax_number(parent_hwnd: int, fax_number: str) -> None:
    """Click the fax-number input field and type the number digit by digit.

    Brother PC-FAX uses a custom control (not a standard Edit), so we click
    the field by position then use keybd_event to send keystrokes.
    The input field sits at roughly 20% from left, 36% from top of the dialog.
    """
    rect = win32gui.GetWindowRect(parent_hwnd)
    dlg_w = rect[2] - rect[0]
    dlg_h = rect[3] - rect[1]

    # Click the number input field
    x = rect[0] + int(dlg_w * 0.22)
    y = rect[1] + int(dlg_h * 0.36)
    _mouse_click(x, y)
    time.sleep(0.2)

    # Clear any existing content
    _send_ctrl_a()
    time.sleep(0.05)
    win32api.keybd_event(0x2E, 0, 0, 0)       # Delete
    win32api.keybd_event(0x2E, 0, 0x0002, 0)
    time.sleep(0.05)

    # Type each digit
    digits = [ch for ch in fax_number if ch.isdigit()]
    for ch in digits:
        _send_vk(ord(ch))

    logger.debug("Typed fax number %s into input field", fax_number)


def _click_add_send_address(parent_hwnd: int) -> None:
    """Click the 'Add Send Address' button to register the typed fax number."""
    # Look for a button with matching text
    buttons: list[int] = []

    def _enum(hwnd, _):
        cls = win32gui.GetClassName(hwnd)
        if cls.lower() in ("button", "static", "bosa_sdm_msword"):
            txt = win32gui.GetWindowText(hwnd).strip().lower()
            if "add send" in txt or "add address" in txt:
                buttons.append(hwnd)

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass

    if buttons:
        win32gui.SendMessage(buttons[0], win32con.BM_CLICK, 0, 0)
        logger.debug("Clicked 'Add Send Address' via BM_CLICK")
        return

    # Fallback: coordinate-based click
    # 'Add Send Address' button is at ~18% x, ~52% y of dialog
    rect = win32gui.GetWindowRect(parent_hwnd)
    dlg_w = rect[2] - rect[0]
    dlg_h = rect[3] - rect[1]
    x = rect[0] + int(dlg_w * 0.18)
    y = rect[1] + int(dlg_h * 0.52)
    _mouse_click(x, y)
    logger.debug("Clicked 'Add Send Address' via coordinate fallback (%d, %d)", x, y)


def _click_start(parent_hwnd: int) -> None:
    """Click the green Start button."""
    buttons: list[int] = []

    def _enum(hwnd, _):
        cls = win32gui.GetClassName(hwnd)
        if cls.lower() in ("button", "bosa_sdm_msword"):
            txt = win32gui.GetWindowText(hwnd)
            if txt.strip().lower() == "start":
                buttons.append(hwnd)

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass

    if buttons:
        win32gui.SendMessage(buttons[0], win32con.BM_CLICK, 0, 0)
        logger.debug("Clicked Start via BM_CLICK")
        return

    # Fallback: Start button is at ~87% x, ~87% y of dialog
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
