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
    """Wait for the Brother PC-FAX dialog, enter the fax number, and send.

    Brother PC-FAX flow:
      1. Click the on-screen keypad digits one by one (most reliable — the
         input field is a custom control that ignores WM_SETTEXT/keybd_event)
      2. Click "Add Send Address" to register the recipient
      3. Click the green "Start" button

    Returns True on success. Raises TimeoutError if the dialog does not appear.
    """
    _require_windows()

    hwnd = _wait_for_window(DIALOG_TITLE, timeout)
    if not hwnd:
        raise TimeoutError(
            f"'{DIALOG_TITLE}' dialog did not appear within {timeout} seconds"
        )

    time.sleep(0.7)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.5)

    _click_keypad_digits(hwnd, fax_number)
    time.sleep(0.4)
    _click_button(hwnd, ["add send address", "add send", "add address"], (0.18, 0.52))
    time.sleep(0.5)
    _click_button(hwnd, ["start"], (0.80, 0.88))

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


def _click_keypad_digits(parent_hwnd: int, fax_number: str) -> None:
    """Enter the fax number by clicking the on-screen keypad buttons.

    Strategy 1 — enumerate child HWNDs whose text is a single digit and
    send BM_CLICK (works when Brother uses real Win32 button controls).
    Strategy 2 — click by screen coordinate using the known keypad layout
    (fallback for custom-rendered controls that have no child HWNDs).
    """
    digits = [ch for ch in fax_number if ch.isdigit()]

    # Strategy 1: BM_CLICK on child buttons
    digit_hwnds: dict[str, int] = {}

    def _enum(hwnd, _):
        txt = win32gui.GetWindowText(hwnd).strip()
        if txt in "0123456789" and txt not in digit_hwnds:
            digit_hwnds[txt] = hwnd

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass

    if len(digit_hwnds) >= 5:
        for ch in digits:
            if ch in digit_hwnds:
                win32gui.SendMessage(digit_hwnds[ch], win32con.BM_CLICK, 0, 0)
                time.sleep(0.09)
        logger.debug("Entered number via BM_CLICK on keypad buttons")
        return

    # Strategy 2: coordinate clicks on the keypad
    # Positions measured from the Brother PC-FAX v3.2 dialog (% of dialog W/H)
    rect = win32gui.GetWindowRect(parent_hwnd)
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    kp = {
        '1': (0.33, 0.74), '2': (0.44, 0.74), '3': (0.55, 0.74),
        '4': (0.33, 0.82), '5': (0.44, 0.82), '6': (0.55, 0.82),
        '7': (0.33, 0.90), '8': (0.44, 0.90), '9': (0.55, 0.90),
        '0': (0.44, 0.97),
    }
    for ch in digits:
        if ch in kp:
            px, py = kp[ch]
            _mouse_click(rect[0] + int(w * px), rect[1] + int(h * py))
            time.sleep(0.09)
    logger.debug("Entered number via keypad coordinate clicks")


def _click_button(parent_hwnd: int, texts: list, fallback_pct: tuple) -> None:
    """Click a button by text match, falling back to a % coordinate."""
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
        logger.debug("Clicked '%s' via BM_CLICK", texts[0])
        return

    rect = win32gui.GetWindowRect(parent_hwnd)
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    x = rect[0] + int(w * fallback_pct[0])
    y = rect[1] + int(h * fallback_pct[1])
    _mouse_click(x, y)
    logger.debug("Clicked '%s' via coordinate fallback (%d, %d)", texts[0], x, y)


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
