"""Check GitHub releases for a newer version of FaxBridge."""
import logging
import threading
import urllib.request
import urllib.error
import json
from typing import Callable, Optional, Tuple

from version import __version__, GITHUB_REPO

logger = logging.getLogger(__name__)

API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"


def _parse_version(tag: str) -> Tuple[int, ...]:
    """Convert 'v1.2.3' or '1.2.3' to (1, 2, 3)."""
    tag = tag.lstrip("v")
    try:
        return tuple(int(x) for x in tag.split("."))
    except ValueError:
        return (0,)


def check_for_update() -> Tuple[bool, str, str]:
    """
    Returns (update_available, latest_version, download_url).
    Raises on network error.
    """
    req = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "FaxBridge-updater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode())

    latest_tag = data.get("tag_name", "")
    latest_ver = latest_tag.lstrip("v")
    current = _parse_version(__version__)
    latest = _parse_version(latest_tag)
    update_available = latest > current
    return update_available, latest_ver, RELEASES_URL


def check_async(callback: Callable[[bool, str, str], None]) -> None:
    """Run update check in background; call callback(available, version, url) on main thread."""
    def _run():
        try:
            available, ver, url = check_for_update()
            callback(available, ver, url)
        except Exception as e:
            logger.debug("Update check failed: %s", e)
            callback(False, "", "")

    threading.Thread(target=_run, daemon=True, name="update-check").start()
