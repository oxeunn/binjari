"""Binjari: every server's GPUs (who runs what), CPU, RAM, and disk, in one window.

    binjari               open the app window
    binjari --no-window   serve on a free port, print the URL, run until Ctrl+C
    binjari --status      print one status snapshot as JSON and exit
    binjari --check       start, fetch the page and the status once, and exit (packaging smoke test)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import socket
import ssl
import sys
import threading
import time
import urllib.request
from dataclasses import asdict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

from binjari import __version__, sshkey, update, widget
from binjari.inventory import (InventoryError, KeychainUnavailable, add_server, data_dir, ensure_config,
                               load_passwords, load_servers, remove_server, reorder_servers, retry_keychain,
                               update_server, validate_target)
from binjari.probe import Prober, Status, error_status

HOST = "127.0.0.1"
POLL_INTERVAL_S = 10
NETWORK_CHECK_S = 5
PAGE = Path(__file__).with_name("dashboard.html")
ICON = Path(__file__).with_name("icon.png")
DEFAULT_SETTINGS = {"columns": 3}


def load_settings() -> dict:
    """View preferences from <data dir>/settings.json, with defaults for anything missing or invalid."""
    try:
        saved = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    columns = saved.get("columns") if isinstance(saved, dict) else None
    return {"columns": columns if columns in (2, 3, 4) else DEFAULT_SETTINGS["columns"]}


def save_settings(changes: dict) -> dict:
    settings = load_settings()
    if "columns" in changes:
        if changes["columns"] not in (2, 3, 4):
            raise ValueError("columns must be 2, 3, or 4")
        settings["columns"] = changes["columns"]
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "settings.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings

logger = logging.getLogger("binjari")
logging.getLogger("paramiko").setLevel(logging.WARNING)


def network_fingerprint(servers: list) -> frozenset:
    """The local addresses this computer would use to reach the servers. They change when Wi-Fi
    switches, a VPN connects or drops, or the network goes away. Sends nothing: connecting a UDP
    socket only picks the route."""
    addresses = set()
    for server in servers:
        try:
            family, _, _, _, address = socket.getaddrinfo(server.hostname, server.port, type=socket.SOCK_DGRAM)[0]
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.connect(address)
                addresses.add(sock.getsockname()[0])
        except OSError:
            addresses.add(None)  # no route or no name: also a state the network can change from
    return frozenset(addresses)


class Monitor:
    """Polls every server on a background thread and keeps the latest snapshot."""

    def __init__(self) -> None:
        self._prober = Prober()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._snapshot: dict = {"updated": None, "error": None, "servers": []}
        self._network: frozenset | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot

    def refresh_soon(self) -> None:
        self._wake.set()

    def retry_now(self, alias: str) -> None:
        retry_keychain()  # a refused keychain is asked again only when the user retries
        self._prober.retry_now(alias)
        self.refresh_soon()

    def drop(self, alias: str) -> None:
        with self._lock:
            self._snapshot = {**self._snapshot,
                              "servers": [s for s in self._snapshot["servers"] if s["alias"] != alias]}
        self.refresh_soon()

    def poll_once(self) -> dict:
        error = None
        try:
            ensure_config()
            servers = load_servers()
        except (InventoryError, OSError) as exc:
            servers, error = [], str(exc)
        try:
            statuses: list[Status] = self._prober.poll(servers, load_passwords([s.alias for s in servers]))
        except KeychainUnavailable as exc:
            # Without the passwords, connecting would fall back to SSH keys and log failed
            # logins on servers that only take passwords, so connect to none of them.
            error = str(exc)
            statuses = [error_status(s, "Waiting for keychain access. Click Retry now.") for s in servers]
        snapshot = {
            "updated": datetime.now().isoformat(timespec="seconds"),
            "interval_s": POLL_INTERVAL_S,
            "error": error,
            "update": update.latest,
            "update_checking": update.checking,
            "servers": [asdict(st) for st in statuses],
        }
        with self._lock:
            self._snapshot = snapshot
        return snapshot

    def check_network(self, slept: bool) -> None:
        """After a network change or sleep, open fresh connections and retry failed servers now."""
        try:
            network = network_fingerprint(load_servers())
        except (InventoryError, OSError):
            return
        if self._network is not None and (network != self._network or slept):
            logger.info("network changed%s; reconnecting", " (woke from sleep)" if slept else "")
            self._prober.network_changed()
            self.refresh_soon()
        self._network = network

    def watch_network(self) -> None:
        while True:
            before = time.time()  # wall clock: it keeps counting while the computer sleeps
            time.sleep(NETWORK_CHECK_S)
            self.check_network(slept=time.time() - before > NETWORK_CHECK_S + 30)

    def publish_widget(self, running: bool = True) -> None:
        try:
            widget.publish(self.snapshot(), running)
        except Exception:  # the window matters more than the widget
            logger.exception("could not update the widget")

    def run_forever(self) -> None:
        while True:
            try:
                self.poll_once()
            except Exception:  # keep the dashboard alive; the next poll may succeed
                logger.exception("poll failed")
            self.publish_widget()
            self._wake.wait(POLL_INTERVAL_S)
            self._wake.clear()


def make_handler(monitor: Monitor, token: str) -> type[BaseHTTPRequestHandler]:
    page = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", token).replace("__VERSION__", __version__)
    icon = ICON.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            logger.debug(fmt, *args)

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: object) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def _authorized(self) -> bool:
            if self.headers.get("X-Token") == token:
                return True
            self._json(HTTPStatus.FORBIDDEN, {"error": "bad token; reload the page"})
            return False

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self) -> None:
            if self.path == "/":
                body = page.replace("__SETTINGS__", json.dumps(load_settings()))
                self._send(HTTPStatus.OK, body.encode(), "text/html; charset=utf-8")
            elif self.path == "/icon.png":
                self._send(HTTPStatus.OK, icon, "image/png")
            elif self.path == "/api/status":
                self._json(HTTPStatus.OK, monitor.snapshot())
            elif self.path == "/api/ssh-key":
                if not self._authorized():
                    return
                try:
                    self._json(HTTPStatus.OK, {"public_key": sshkey.public_key()})
                except OSError as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": f"could not create the key: {exc}"})
            elif self.path == "/api/ping":
                self._json(HTTPStatus.OK, {"app": "binjari"})
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._authorized():
                return
            try:
                if self.path == "/api/servers":
                    body = self._body()
                    add_server(str(body.get("alias", "")).strip(), str(body.get("hostname", "")).strip(),
                               str(body.get("user", "")).strip(), int(body.get("port") or 22),
                               str(body.get("password", "")))
                elif self.path == "/api/settings":
                    self._json(HTTPStatus.OK, save_settings(self._body()))
                    return
                elif self.path == "/api/update/check":
                    update.check_now()
                    self._json(HTTPStatus.OK, {"ok": True})
                    return
                elif self.path == "/api/update/restart":
                    update.restart_now()
                    self._json(HTTPStatus.OK, {"ok": True})
                    return
                elif self.path == "/api/ssh-key/install":
                    body = self._body()
                    hostname, user = str(body.get("hostname", "")).strip(), str(body.get("user", "")).strip()
                    port = int(body.get("port") or 22)
                    validate_target(hostname, user, port)
                    alias = str(body.get("alias") or "")
                    password = str(body.get("password") or "")
                    if not password and alias:  # editing a server: install with its stored password
                        password = load_passwords([alias]).get(alias, "")
                    if not password:
                        raise InventoryError("enter the server's password to install the key")
                    sshkey.install_key(hostname, user, port, password)
                elif self.path == "/api/order":
                    reorder_servers([str(a) for a in self._body().get("aliases", [])])
                elif self.path.startswith("/api/servers/") and self.path.endswith("/retry"):
                    monitor.retry_now(unquote(self.path.removeprefix("/api/servers/").removesuffix("/retry")))
                    self._json(HTTPStatus.OK, {"ok": True})
                    return
                elif self.path.startswith("/api/servers/"):  # edit; an omitted password keeps the stored one
                    body = self._body()
                    password = body.get("password")
                    update_server(unquote(self.path.removeprefix("/api/servers/")),
                                  str(body.get("alias", "")).strip(), str(body.get("hostname", "")).strip(),
                                  str(body.get("user", "")).strip(), int(body.get("port") or 22),
                                  None if password is None else str(password))
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return
            except (InventoryError, ValueError, RuntimeError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            monitor.refresh_soon()
            self._json(HTTPStatus.OK, {"ok": True})

        def do_DELETE(self) -> None:
            if not self._authorized():
                return
            if not self.path.startswith("/api/servers/"):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            alias = unquote(self.path.removeprefix("/api/servers/"))
            try:
                remove_server(alias)
            except InventoryError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            monitor.drop(alias)
            self._json(HTTPStatus.OK, {"ok": True})

    return Handler


def start_server() -> tuple[ThreadingHTTPServer, Monitor, str]:
    """Serve the dashboard on a free port in background threads; return the server, the poller, and the URL."""
    monitor = Monitor()
    threading.Thread(target=monitor.run_forever, daemon=True).start()
    threading.Thread(target=monitor.watch_network, daemon=True).start()
    update.start(data_dir() / "updates", monitor.refresh_soon)
    server = ThreadingHTTPServer((HOST, 0), make_handler(monitor, secrets.token_urlsafe(24)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://{HOST}:{server.server_address[1]}/"
    logger.info("binjari %s serving on %s, data in %s", __version__, url, data_dir())
    return server, monitor, url


def open_window(url: str, quit: Callable[[], None]) -> None:
    import webview  # imported here so --status and --check work without a GUI toolkit

    # Wide enough for four server cards side by side, but never wider than the screen.
    try:
        screen = webview.screens[0]
    except Exception:  # no screen information on this platform: use the defaults below
        screen = None
    width = min(1440, int(screen.width * 0.94)) if screen else 1440
    height = min(900, int(screen.height * 0.88)) if screen else 900
    window = webview.create_window("Binjari", url, width=width, height=height, min_size=(520, 400), text_select=True)
    update.close_window = window.destroy
    if sys.platform == "darwin":
        _keep_running_when_closed(window, quit)
    webview.start(_use_bundle_icon if sys.platform == "darwin" else None)


def _keep_running_when_closed(window, quit: Callable[[], None]) -> None:
    """On macOS, closing the window only hides it, so the widget stays current; the Dock icon shows
    it again and Quit (Cmd+Q) quits. pywebview reports both closing and quitting as `closing`, so a
    quit is marked first, in the app delegate. Quitting ends the process inside AppKit, before
    webview.start() returns, so `quit` runs there too."""
    import objc
    from webview.platforms.cocoa import BrowserView

    quitting = threading.Event()

    class BinjariAppDelegate(BrowserView.AppDelegate):
        def applicationShouldTerminate_(self, app):
            quitting.set()
            return objc.super(BinjariAppDelegate, self).applicationShouldTerminate_(app)

        def applicationWillTerminate_(self, notification):
            quit()

        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            window.show()
            return True

    BrowserView.AppDelegate = BinjariAppDelegate

    def closing():
        if quitting.is_set():
            return None
        window.hide()
        return False  # cancels the close

    window.events.closing += closing


def _use_bundle_icon() -> None:
    """Show the full-size icon in the Dock; macOS 26+ frames a plain .icns otherwise."""
    try:
        from AppKit import NSApplication, NSImage
        from PyObjCTools import AppHelper

        icon = Path(sys.executable).resolve().parent.parent / "Resources" / "AppIcon.icns"
        if icon.exists():
            image = NSImage.alloc().initWithContentsOfFile_(str(icon))
            AppHelper.callAfter(NSApplication.sharedApplication().setApplicationIconImage_, image)
    except Exception:  # cosmetic only
        logger.debug("could not set the Dock icon", exc_info=True)


def check() -> int:
    """Smoke test for packaged builds: the page and the status endpoint answer."""
    import webview  # noqa: F401  # the window toolkit must be bundled too

    server, _, url = start_server()
    with urllib.request.urlopen(url, timeout=10) as resp:
        page = resp.read().decode()
    with urllib.request.urlopen(url + "api/status", timeout=10) as resp:
        json.load(resp)
    server.shutdown()
    ok = "<title>Binjari</title>" in page and "__TOKEN__" not in page
    # The update check must reach GitHub over verified TLS from the bundled app. A missing
    # network is fine here; a certificate failure means certifi was not bundled.
    try:
        found = update.fetch()
        note = f"update check ok (newer: {found['version'] if found else 'none'})"
    except ssl.SSLCertVerificationError as exc:
        ok, note = False, f"update check FAILED certificate verification: {exc}"
    except OSError as exc:
        note = f"update check skipped, no network: {exc}"
    print(f"binjari {__version__} check {'ok' if ok else 'FAILED'}: {url}; {note}", flush=True)
    return 0 if ok else 1


def setup_logging() -> None:
    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(log_dir / "binjari.log", maxBytes=1_000_000,
                                                           backupCount=2, encoding="utf-8")]
    if sys.stderr is not None:  # None in a windowed build
        handlers.append(logging.StreamHandler())
    level = logging.DEBUG if os.environ.get("BINJARI_DEBUG") else logging.INFO  # DEBUG also logs each request
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="binjari", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=__version__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-window", action="store_true", help="serve and print the URL instead of opening a window")
    mode.add_argument("--status", action="store_true", help="print one snapshot as JSON and exit")
    mode.add_argument("--check", action="store_true", help="smoke test: serve, fetch once, exit")
    # macOS passes -psn_... to apps opened from Finder on older versions; ignore what we do not know.
    args, _ = parser.parse_known_args(argv)
    setup_logging()
    if args.status:
        print(json.dumps(Monitor().poll_once(), indent=2))
        return 0
    if args.check:
        return check()
    server, monitor, url = start_server()
    quitting = threading.Lock()

    def quit() -> None:
        if not quitting.acquire(blocking=False):
            return  # already ran: on macOS both AppKit and the finally below call this
        server.shutdown()
        monitor.publish_widget(running=False)  # the widget says Binjari is off rather than show old GPUs as live
        update.apply_if_ready()  # a downloaded update installs as the app quits

    try:
        if args.no_window:
            print(url, flush=True)
            threading.Event().wait()
        else:
            open_window(url, quit)
    except KeyboardInterrupt:
        pass
    except Exception:
        logger.exception("the window failed")
        raise
    finally:
        quit()
    return 0
