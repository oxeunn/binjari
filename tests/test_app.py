from binjari import inventory
from binjari.app import Monitor


def test_refused_keychain_connects_to_no_server(isolated, monkeypatch):
    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.add_server("keys-only", "192.0.2.11", "alice", 22, "")
    inventory.retry_keychain()
    isolated.refuse = True
    monitor = Monitor()
    monkeypatch.setattr(monitor._prober, "poll", lambda *a: (_ for _ in ()).throw(AssertionError("connected")))

    snapshot = monitor.poll_once()

    assert "denied" in snapshot["error"]
    assert [s["error"] for s in snapshot["servers"]] == ["Waiting for keychain access. Click Retry now."] * 2


def test_settings_default_save_and_reject(isolated):
    from binjari.app import load_settings, save_settings

    assert load_settings() == {"columns": 3}
    assert save_settings({"columns": 2}) == {"columns": 2}
    assert load_settings() == {"columns": 2}
    import pytest

    with pytest.raises(ValueError):
        save_settings({"columns": 7})
    assert load_settings() == {"columns": 2}


def test_page_carries_settings_and_icon(isolated):
    import json
    import urllib.request

    from binjari.app import start_server

    server, url = start_server()
    try:
        page = urllib.request.urlopen(url).read().decode()
        icon = urllib.request.urlopen(url + "icon.png").read()
    finally:
        server.shutdown()
    assert f"let settings = {json.dumps({'columns': 3})};" in page
    assert icon[:8] == b"\x89PNG\r\n\x1a\n"
