"""What the macOS widget shows: widget.json in the data folder, and asking macOS to redraw it.

macOS limits how often a widget redraws, so the app asks only when something the widget shows
changed (a GPU freed or taken, a server down or back), not on every 10-second poll.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

from binjari.inventory import data_dir

logger = logging.getLogger(__name__)
_lock = threading.Lock()  # the poll thread and the quitting main thread both publish
_shown: tuple | None = None  # (running, what the widget shows) at the last redraw
_reload = None


def path() -> Path:
    return data_dir() / "widget.json"


def payload(snapshot: dict, running: bool = True) -> dict:
    if snapshot["updated"] is None:  # quit before the first poll: keep the servers the widget shows
        try:
            servers = json.loads(path().read_text(encoding="utf-8"))["servers"]
        except (OSError, ValueError, KeyError):
            servers = []
    else:
        servers = [{"alias": s["alias"], "down": bool(s["error"]),
                    "gpus": [{"free": g["free"], "util": g["util_pct"], "users": [u["user"] for u in g["users"]]}
                             for g in s["gpus"]]}
                   for s in snapshot["servers"]]
    return {"updated": datetime.now().astimezone().isoformat(timespec="seconds"), "running": running, "servers": servers}


def publish(snapshot: dict, running: bool = True) -> None:
    """Write the widget's data, and redraw the widget if what it shows changed."""
    global _shown
    with _lock:
        if _shown is not None and not _shown[0]:  # Binjari is quitting; a last poll must not undo "off"
            return
        data = payload(snapshot, running)
        tmp = path().with_name("widget.json.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path())
        shown = (running, [(s["alias"], s["down"], [(g["free"], g["users"]) for g in s["gpus"]])
                           for s in data["servers"]])
        if shown != _shown:
            _shown = shown
            reload_widgets()


def reload_widgets() -> None:
    """WidgetKit has only a Swift API, so the packaged app carries a small library that calls it."""
    global _reload
    if _reload is None:
        _reload = False
        bundle = getattr(sys, "_MEIPASS", None)  # only in the packaged app, never a path relative to the cwd
        lib = Path(bundle) / "libBinjariWidgetReload.dylib" if bundle else None
        if sys.platform == "darwin" and lib and lib.is_file():
            try:
                _reload = ctypes.CDLL(str(lib)).binjari_reload_widgets
            except OSError:
                logger.warning("could not load %s", lib, exc_info=True)
    if _reload:
        _reload()
        logger.debug("asked macOS to redraw the widget")
