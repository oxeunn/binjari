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


def test_check_for_updates_needs_the_token_and_wakes_the_checker(isolated, monkeypatch):
    import urllib.error
    import urllib.request

    from binjari import update
    from binjari.app import start_server

    woken = []
    monkeypatch.setattr(update, "check_now", lambda: woken.append(True))
    monkeypatch.setattr(update, "start", lambda *a: None)  # no real network in tests
    server, url = start_server()
    try:
        page = urllib.request.urlopen(url).read().decode()
        token = page.split('const TOKEN = "')[1].split('"')[0]
        refused = urllib.request.Request(url + "api/update/check", data=b"{}", method="POST")
        try:
            urllib.request.urlopen(refused)
            raise AssertionError("accepted without the token")
        except urllib.error.HTTPError as err:
            assert err.code == 403
        ok = urllib.request.Request(url + "api/update/check", data=b"{}", method="POST", headers={"X-Token": token})
        assert urllib.request.urlopen(ok).status == 200
    finally:
        server.shutdown()
    assert woken == [True]
    assert "Binjari <b>" in page and "__VERSION__" not in page
