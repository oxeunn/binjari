import hashlib
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from binjari import update

INSTALLER = b"pretend installer bytes"


@pytest.fixture
def release_server(tmp_path, monkeypatch):
    """A fake GitHub release on localhost: the API document plus the installer and its checksum."""
    def publish(tag, checksum=None):
        (tmp_path / "Installer").write_bytes(INSTALLER)
        digest = checksum or hashlib.sha256(INSTALLER).hexdigest()
        (tmp_path / "Installer.sha256").write_text(f"{digest}  Installer\n")
        base = f"http://127.0.0.1:{port}"
        (tmp_path / "latest.json").write_text(json.dumps({
            "tag_name": tag, "html_url": f"https://github.com/oxeunn/binjari/releases/tag/{tag}",
            "assets": [{"name": update.ASSET or "Installer", "browser_download_url": f"{base}/Installer"},
                       {"name": f"{update.ASSET or 'Installer'}.sha256", "browser_download_url": f"{base}/Installer.sha256"}],
        }))
        monkeypatch.setenv("BINJARI_UPDATE_URL", f"{base}/latest.json")

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(tmp_path)))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(update, "_open", lambda url, accept="": __import__("urllib.request").request.urlopen(url))
    monkeypatch.setattr(update, "__version__", "1.1.0")
    monkeypatch.setattr(update, "latest", None)
    monkeypatch.setattr(update, "_installer", None)
    yield publish
    server.shutdown()


def test_versions_compare_as_numbers(release_server):
    release_server("v1.10.0")
    assert update.fetch()["version"] == "1.10.0"
    release_server("v1.1.0")
    assert update.fetch() is None


def test_installed_app_downloads_and_verifies(release_server, tmp_path, monkeypatch):
    monkeypatch.setattr(update, "ASSET", "Binjari.dmg")
    monkeypatch.setattr(update, "app_location", lambda: tmp_path / "Binjari.app")
    release_server("v1.2.0")
    update.check_once(tmp_path / "updates")
    assert update.latest["status"] == "ready"
    assert (tmp_path / "updates" / "Binjari.dmg").read_bytes() == INSTALLER


def test_a_bad_checksum_is_refused(release_server, tmp_path, monkeypatch):
    monkeypatch.setattr(update, "ASSET", "Binjari.dmg")
    monkeypatch.setattr(update, "app_location", lambda: tmp_path / "Binjari.app")
    release_server("v1.2.0", checksum="0" * 64)
    update.check_once(tmp_path / "updates")
    assert update.latest["status"] == "failed" and "checksum" in update.latest["error"]
    assert not (tmp_path / "updates" / "Binjari.dmg").exists()
    assert update.apply_if_ready() is False


def test_a_copy_that_cannot_update_itself_only_links(release_server, tmp_path, monkeypatch):
    monkeypatch.setattr(update, "app_location", lambda: None)
    release_server("v1.2.0")
    update.check_once(tmp_path / "updates")
    assert update.latest["status"] == "available"
    assert not (tmp_path / "updates").exists()
