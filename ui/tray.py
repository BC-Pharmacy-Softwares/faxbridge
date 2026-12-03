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
    """Load PharmAid brand icon, fall back to generated icon."""
    from pathlib import Path
    import sys

    # Look for icon.png beside the executable or in assets/
    candidates = [
        Path(sys.executable).parent / "assets" / "icon.png",
        Path(__file__).parent.parent / "assets" / "icon.png",
    ]
    for p in candidates:
        if p.exists():
            try:
                return Image.open(p).convert("RGBA").resize((64, 64), Image.LANCZOS)
            except Exception:
                pass

    # Fallback: draw a minimal PharmAid-branded icon
    img = Image.new("RGBA", (64, 64), (30, 22, 37))
    d = ImageDraw.Draw(img)
    # Gold "R" approximated as shapes
    d.rectangle([14, 10, 22, 54], fill=(255, 176, 0))   # R stem
    d.rectangle([22, 10, 42, 18], fill=(255, 176, 0))   # R top bar
    d.rectangle([22, 28, 42, 36], fill=(255, 176, 0))   # R middle bar
    d.rectangle([34, 10, 42, 36], fill=(255, 176, 0))   # R bowl right
    d.polygon([(28, 36), (50, 54), (42, 54), (22, 36)], fill=(255, 176, 0))  # R leg
    # Plum "A" chevron underneath
    d.polygon([(18, 54), (32, 32), (46, 54)], fill=(73, 35, 79))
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
        self.app.after(80, lambda: self.app.show_page("Send Fax"))

    def _quit(self, icon=None, item=None) -> None:
        self.stop()
        self.app.after(0, self.app.destroy)
