"""FaxBridge — inbound & outbound fax management for WinRx pharmacies.

Entry point. Run this file directly (python main.py) or as the PyInstaller .exe.
"""
import logging
import os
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


def main() -> None:
    logger.info("FaxBridge starting")

    from config import Config
    config = Config.load()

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


if __name__ == "__main__":
    main()
