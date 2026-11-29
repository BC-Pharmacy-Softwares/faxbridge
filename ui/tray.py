import logging
import threading

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

logger = logging.getLogger(__name__)


def _make_icon() -> "Image.Image":
    """Generate a simple blue fax icon (64×64)."""
    img = Image.new("RGB", (64, 64), "#1E3A5F")
    d = ImageDraw.Draw(img)
    # White rectangle representing a fax page
    d.rectangle([14, 10, 50, 54], fill="white")
    # Blue horizontal lines (text simulation)
    for y in [20, 26, 32, 38]:
        d.rectangle([20, y, 44, y + 2], fill="#2563EB")
    # Small "F" icon in bottom-right corner
    d.rectangle([38, 44, 50, 54], fill="#2563EB")
    return img


class TrayIcon:
    def __init__(self, app):
        self.app = app
        self._icon: "pystray.Icon | None" = None

    def start(self) -> None:
        if not HAS_TRAY:
            logger.warning("pystray / Pillow not available — tray icon disabled")
            return

        menu = pystray.Menu(
            pystray.MenuItem("Show FaxBridge", self._show, default=True),
            pystray.MenuItem("Send Fax", self._send_fax),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )

        self._icon = pystray.Icon(
            name="FaxBridge",
            icon=_make_icon(),
            title="FaxBridge",
            menu=menu,
        )

        t = threading.Thread(target=self._icon.run, daemon=True, name="tray")
        t.start()
        logger.info("Tray icon started")

    def notify(self, title: str, message: str) -> None:
        if self._icon:
            try:
                self._icon.notify(message, title)
            except Exception:
                pass

    def stop(self) -> None:
        if self._icon:
            self._icon.stop()

    # ── Menu actions ─────────────────────────────────────────────────────────

    def _show(self, icon=None, item=None) -> None:
        self.app.after(0, self._do_show)

    def _do_show(self) -> None:
        self.app.deiconify()
        self.app.lift()
        self.app.focus_force()

    def _send_fax(self, icon=None, item=None) -> None:
        self.app.after(0, self._do_send_fax)

    def _do_send_fax(self) -> None:
        self._do_show()
        self.app.after(80, lambda: self.app.tabs.set("Send Fax"))

    def _quit(self, icon=None, item=None) -> None:
        self.stop()
        self.app.after(0, self.app.destroy)
