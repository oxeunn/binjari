"""Keep Binjari up to date from its GitHub releases.

At start and every 12 hours the app asks GitHub for the latest release. When it is newer:

* An installed app (Binjari.app on macOS, the installed Binjari.exe on Windows) downloads the
  installer for its platform in the background and checks it against the release's .sha256.
  The page then offers "Restart to update"; otherwise the update installs when the app quits.
* Anything else (running from source, or an app folder Binjari cannot write) shows a link to
  the release page instead.

`latest` is what the page shows: None, or {"version", "url", "status", "error"} where status is
"available" (link only), "downloading", "ready", or "failed". BINJARI_UPDATE_URL replaces the
GitHub API address (used by tests to serve a fake release). Failures never interrupt the app.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

import certifi

from binjari import __version__

LATEST_URL = "https://api.github.com/repos/oxeunn/binjari/releases/latest"
CHECK_EVERY_S = 12 * 3600
ASSET = {"darwin": "Binjari.dmg", "win32": "Binjari-Setup.exe"}.get(sys.platform)

logger = logging.getLogger(__name__)
latest: dict | None = None
_installer: Path | None = None  # verified download, ready to apply
_restart_requested = False
close_window = None  # set by the app: closes the window so main() can apply the update


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def _open(url: str, accept: str = "application/octet-stream"):
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"Binjari/{__version__}"})
    # Bundled apps cannot rely on the system's certificate store, so use certifi's.
    context = ssl.create_default_context(cafile=certifi.where())
    return urllib.request.urlopen(request, timeout=30, context=context)


def fetch() -> dict | None:
    """The latest release if it is newer than this build, else None. Raises on network errors."""
    with _open(os.environ.get("BINJARI_UPDATE_URL", LATEST_URL), "application/vnd.github+json") as resp:
        release = json.load(resp)
    tag = str(release.get("tag_name", ""))
    if version_tuple(tag) <= version_tuple(__version__):
        return None
    assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets", [])}
    return {"version": tag.lstrip("v"), "url": str(release.get("html_url", "")), "assets": assets}


def app_location() -> Path | None:
    """What an update replaces: the .app bundle on macOS, the install folder on Windows.
    None when this copy cannot update itself."""
    if not getattr(sys, "frozen", False) or ASSET is None:
        return None
    exe = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        bundle = exe.parents[2]  # Binjari.app/Contents/MacOS/Binjari
        writable = bundle.suffix == ".app" and os.access(bundle.parent, os.W_OK) and os.access(bundle, os.W_OK)
        return bundle if writable else None
    return exe.parent if os.access(exe.parent, os.W_OK) else None


def download(release: dict, folder: Path) -> Path:
    """Download this platform's installer and check it against the release's .sha256."""
    url, sum_url = release["assets"].get(ASSET), release["assets"].get(f"{ASSET}.sha256")
    if not url or not sum_url:
        raise RuntimeError(f"the release has no {ASSET} with a checksum")
    with _open(sum_url) as resp:
        expected = resp.read().decode().split()[0].lower()
    folder.mkdir(parents=True, exist_ok=True)
    target, digest = folder / ASSET, hashlib.sha256()
    partial = target.with_name(target.name + ".part")
    with _open(url) as resp, partial.open("wb") as out:
        while chunk := resp.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != expected:
        partial.unlink(missing_ok=True)
        raise RuntimeError("the download does not match its checksum")
    partial.replace(target)
    return target


def check_once(folder: Path) -> None:
    global latest, _installer
    release = fetch()
    if release is None:
        latest, _installer = None, None
        return
    if latest and latest["version"] == release["version"] and latest["status"] in ("downloading", "ready"):
        return
    notice = {"version": release["version"], "url": release["url"], "status": "available", "error": None}
    if app_location() is not None:
        latest = {**notice, "status": "downloading"}
        try:
            _installer = download(release, folder)
            latest = {**notice, "status": "ready"}
        except Exception as exc:  # the link still works
            logger.warning("update download failed: %s", exc)
            latest = {**notice, "status": "failed", "error": str(exc)}
    else:
        latest = notice


_wake = threading.Event()  # check_now() sets it to skip the rest of the 12-hour wait
checking = False  # a check is running; the settings panel says "Checking…"


def run_forever(folder: Path, on_change) -> None:
    global checking
    while True:
        before = latest
        checking = True
        on_change()
        try:
            check_once(folder)
        except Exception as exc:  # offline, rate-limited, GitHub down: try again later
            logger.info("update check failed: %s", exc)
        finally:
            checking = False
        on_change()
        _wake.wait(CHECK_EVERY_S)
        _wake.clear()


def start(folder: Path, on_change) -> None:
    threading.Thread(target=run_forever, args=(folder, on_change), daemon=True).start()


def check_now() -> None:
    """The settings panel's "Check for updates": check at once instead of within 12 hours."""
    _wake.set()


def restart_now() -> None:
    """The page's "Restart to update": close the window; main() then applies and relaunches."""
    global _restart_requested
    if _installer is None:
        raise RuntimeError("no update is ready")
    _restart_requested = True
    if close_window:
        close_window()


def apply_if_ready() -> bool:
    """Called as the app quits. Installs a ready update, relaunching if the user asked to."""
    if _installer is None or app_location() is None:
        return False
    try:
        if sys.platform == "darwin":
            _apply_macos(_installer, app_location(), _restart_requested)
        else:
            _apply_windows(_installer, _restart_requested)
        return True
    except Exception:
        logger.exception("could not apply the update")
        return False


def _apply_macos(dmg: Path, app: Path, relaunch: bool) -> None:
    """Copy the new Binjari.app beside the running one, then swap the two names."""
    staged, old = app.with_name(".Binjari-update.app"), app.with_name(".Binjari-old.app")
    for leftover in (staged, old):
        shutil.rmtree(leftover, ignore_errors=True)
    with tempfile.TemporaryDirectory() as tmp:
        mount = Path(tmp) / "mnt"
        subprocess.run(["hdiutil", "attach", "-nobrowse", "-noautoopen", "-quiet", "-mountpoint", str(mount), str(dmg)],
                       check=True)
        try:
            subprocess.run(["ditto", str(mount / "Binjari.app"), str(staged)], check=True)
        finally:
            subprocess.run(["hdiutil", "detach", "-quiet", str(mount)], check=False)
    app.rename(old)
    staged.rename(app)
    shutil.rmtree(old, ignore_errors=True)
    # The widget extension keeps running the old version, and macOS throws away what it draws
    # ("Bundle version did not match"), leaving the widget stuck on "Binjari is off". Stop it so
    # macOS starts the new one.
    subprocess.run(["pkill", "-x", "BinjariWidget"], check=False)
    logger.info("updated %s", app)
    if relaunch:
        # `open` starts the app with a fresh environment; carry over BINJARI_* settings.
        env = [arg for k, v in os.environ.items() if k.startswith("BINJARI_") for arg in ("--env", f"{k}={v}")]
        subprocess.Popen(["open", "-n", str(app), *env])


def _apply_windows(setup: Path, relaunch: bool) -> None:
    """Run the installer silently once this process has exited; it reopens Binjari on request."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      f"/RELAUNCH={1 if relaunch else 0}"], creationflags=flags, close_fds=True)
    logger.info("started the installer %s", setup)
