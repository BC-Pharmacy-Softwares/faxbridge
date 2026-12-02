"""FaxBridge — inbound & outbound fax management for WinRx pharmacies.

Entry point. Run this file directly (python main.py) or as the PyInstaller .exe.
"""
import logging
import os
import socket
import sys
from pathlib import Path

# ── Logging ──────────────────────────────────────────────────────────────────
LOG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "faxbridge.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)

# Port reserved for the single-instance lock (loopback only, never accessible externally)
_INSTANCE_PORT = 17832


def _try_lock() -> socket.socket | None:
    """Bind to the loopback lock port. Returns the socket if we are the first
    instance, or None if another instance is already running."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    try:
        s.bind(("127.0.0.1", _INSTANCE_PORT))
        return s
    except OSError:
        s.close()
        return None


def main() -> None:
    # ── Single-instance guard ─────────────────────────────────────────────────
    _lock = _try_lock()
    if _lock is None:
        logger.warning("Another FaxBridge instance is already running — exiting.")
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                "FaxBridge is already running.\nCheck the system tray (↓ near the clock).",
                "FaxBridge",
                0x40,   # MB_ICONINFORMATION
            )
        except Exception:
            pass
        return

    logger.info("FaxBridge starting")

    from config import Config
    config = Config.load()

    # Patch any existing WINMAIL_RECEIVED rows that have NULL string columns —
    # WinRx v10 crashes in DisplayInbox() on DBNull → String casts.
    try:
        from db.winrx import patch_null_string_columns
        patch_null_string_columns(config)
    except Exception as _e:
        logger.warning("Startup NULL patch skipped: %s", _e)

    from ui.app import FaxBridgeApp
    from ui.tray import TrayIcon

    app = FaxBridgeApp(config)
    tray = TrayIcon(app)

    app.protocol("WM_DELETE_WINDOW", app.on_close)
    tray.start()

    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        logger.info("FaxBridge stopped")
        _lock.close()


if __name__ == "__main__":
    main()
