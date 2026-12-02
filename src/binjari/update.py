"""Tell the user when a newer Binjari is on GitHub.

Asks the GitHub API for the latest release when the app starts and every 12 hours after.
Sends nothing but the request itself (User-Agent "Binjari/<version>"). Any failure is
silent: no network simply means no notice.
"""

from __future__ import annotations

import json
import logging
import re
import ssl
import threading
import urllib.request

import certifi

from binjari import __version__

LATEST_URL = "https://api.github.com/repos/oxeunn/binjari/releases/latest"
CHECK_EVERY_S = 12 * 3600

logger = logging.getLogger(__name__)
latest: dict | None = None  # {"version": "1.2.0", "url": release page} when newer than this build


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def fetch() -> dict | None:
    """The latest release if it is newer than this build, else None. Raises on network errors."""
    request = urllib.request.Request(LATEST_URL, headers={"Accept": "application/vnd.github+json",
                                                          "User-Agent": f"Binjari/{__version__}"})
    # Bundled apps cannot rely on the system's certificate store, so use certifi's.
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(request, timeout=10, context=context) as resp:
        release = json.load(resp)
    tag = str(release.get("tag_name", ""))
    if version_tuple(tag) > version_tuple(__version__):
        return {"version": tag.lstrip("v"), "url": str(release.get("html_url", ""))}
    return None


def run_forever(on_change) -> None:
    global latest
    stop = threading.Event()
    while True:
        try:
            found = fetch()
            if found != latest:
                latest = found
                on_change()
        except Exception as exc:  # offline, rate-limited, GitHub down: try again later
            logger.info("update check failed: %s", exc)
        stop.wait(CHECK_EVERY_S)


def start(on_change) -> None:
    threading.Thread(target=run_forever, args=(on_change,), daemon=True).start()
