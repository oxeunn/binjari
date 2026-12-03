import pytest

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

    server, _, url = start_server()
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
    server, _, url = start_server()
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


def test_install_endpoint_falls_back_to_the_stored_password(isolated, monkeypatch):
    import json
    import urllib.error
    import urllib.request

    from binjari import inventory, probe, sshkey, update
    from binjari.app import start_server

    monkeypatch.setattr(update, "start", lambda *a: None)
    monkeypatch.setattr(probe.Prober, "poll", lambda self, servers, passwords: [])  # no real SSH
    installed = []
    monkeypatch.setattr(sshkey, "install_key", lambda *args: installed.append(args))
    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 2222, "s3cret")

    def post(body, token):
        headers = {"Content-Type": "application/json"} | ({"X-Token": token} if token else {})
        req = urllib.request.Request(url + "api/ssh-key/install", data=json.dumps(body).encode(),
                                     method="POST", headers=headers)
        return urllib.request.urlopen(req)

    server, _, url = start_server()
    try:
        token = urllib.request.urlopen(url).read().decode().split('const TOKEN = "')[1].split('"')[0]
        with pytest.raises(urllib.error.HTTPError) as refused:
            post({"hostname": "192.0.2.10", "user": "alice", "port": 22, "alias": "lab1"}, None)
        assert refused.value.code == 403

        assert post({"hostname": "192.0.2.10", "user": "alice", "port": 22,
                     "password": "", "alias": "lab1"}, token).status == 200

        with pytest.raises(urllib.error.HTTPError) as empty:
            post({"hostname": "192.0.2.11", "user": "alice", "port": 22, "password": "", "alias": ""}, token)
        assert empty.value.code == 400
        assert "enter the server's password" in json.load(empty.value)["error"]
    finally:
        server.shutdown()
    assert installed == [("192.0.2.10", "alice", 22, "s3cret")]


def test_edit_endpoint_changes_the_server(isolated, monkeypatch):
    import json
    import urllib.request

    from binjari import inventory, update
    from binjari.app import start_server

    monkeypatch.setattr(update, "start", lambda *a: None)
    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    server, _, url = start_server()
    try:
        token = urllib.request.urlopen(url).read().decode().split('const TOKEN = "')[1].split('"')[0]
        body = json.dumps({"alias": "gpu1", "hostname": "192.0.2.20", "user": "bob", "port": 2200}).encode()
        req = urllib.request.Request(url + "api/servers/lab1", data=body, method="POST",
                                     headers={"X-Token": token, "Content-Type": "application/json"})
        assert urllib.request.urlopen(req).status == 200
    finally:
        server.shutdown()
    assert inventory.load_servers() == [inventory.Server("gpu1", "192.0.2.20", "bob", 2200)]
    assert inventory.load_passwords(["gpu1"]) == {"gpu1": "s3cret"}


def test_widget_gets_each_poll_and_redraws_only_when_a_gpu_or_server_changes(isolated, monkeypatch):
    import json

    from binjari import widget
    from binjari.inventory import Server
    from binjari.probe import Gpu, GpuUser, error_status, parse_status

    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "")
    server = Server("lab1", "192.0.2.10", "alice", 22)
    answers = []
    monitor = Monitor()
    monkeypatch.setattr(monitor._prober, "poll", lambda servers, pw: [answers[-1]])
    monkeypatch.setattr(widget, "_shown", None)
    redraws = []
    monkeypatch.setattr(widget, "reload_widgets", lambda: redraws.append(1))

    def poll(status):
        answers.append(status)
        monitor.poll_once()
        monitor.publish_widget()
        return json.loads(widget.path().read_text())

    busy = parse_status(server, "##GPU\n0, GPU-a, NVIDIA A100, 90, 40000, 81920, 60\n"
                                "1, GPU-b, NVIDIA A100, 0, 5, 81920, 30\n##APPS\n"
                                "GPU-a, 7, 40000, bob python train.py\n##SYS\n")
    data = poll(busy)
    assert data["running"] and data["servers"] == [{"alias": "lab1", "down": False, "gpus": [
        {"free": False, "util": 90, "users": ["bob"]}, {"free": True, "util": 0, "users": []}]}]
    hotter = parse_status(server, "##GPU\n0, GPU-a, NVIDIA A100, 97, 41000, 81920, 66\n"
                                  "1, GPU-b, NVIDIA A100, 0, 5, 81920, 30\n##APPS\n"
                                  "GPU-a, 7, 41000, bob python train.py\n##SYS\n")
    assert poll(hotter)["servers"][0]["gpus"][0]["util"] == 97
    assert len(redraws) == 1  # only the numbers moved: written, not redrawn
    assert poll(error_status(server, "Unreachable: timed out (next retry in 60s)"))["servers"][0]["down"]
    poll(error_status(server, "Unreachable: timed out (next retry in 50s)"))
    assert len(redraws) == 2

    monitor.publish_widget(running=False)
    monitor.publish_widget()  # a poll that finishes while Binjari quits
    assert not json.loads(widget.path().read_text())["running"] and len(redraws) == 3


def test_network_change_or_waking_reconnects_at_once(isolated, monkeypatch):
    from binjari import app

    networks = iter([{"10.0.0.5"}, {"10.0.0.5"}, {"10.8.0.2"}, {"10.8.0.2"}, {"10.8.0.2"}])
    monkeypatch.setattr(app, "network_fingerprint", lambda servers: frozenset(next(networks)))
    inventory.ensure_config()
    monitor = Monitor()
    changes = []
    monkeypatch.setattr(monitor._prober, "network_changed", lambda: changes.append(1))

    woken = []
    for slept in (False, False, False, False, True):  # first look, same, VPN up, same, woke from sleep
        monitor._wake.clear()
        monitor.check_network(slept)
        woken.append(monitor._wake.is_set())
    assert woken == [False, False, True, False, True] and len(changes) == 2


def test_network_fingerprint_is_the_route_to_each_server():
    from binjari.app import network_fingerprint
    from binjari.inventory import Server

    assert network_fingerprint([Server("here", "127.0.0.1", "a", 22)]) == {"127.0.0.1"}
    assert network_fingerprint([Server("nowhere", "no-such-host.invalid", "a", 22)]) == {None}


def test_quitting_before_the_first_poll_keeps_the_servers_the_widget_shows(isolated, monkeypatch):
    import json

    from binjari import widget

    monkeypatch.setattr(widget, "_shown", None)
    monkeypatch.setattr(widget, "reload_widgets", lambda: None)
    shown = [{"alias": "lab1", "down": False, "gpus": [{"free": True, "util": 0, "users": []}]}]
    widget.path().write_text(json.dumps({"updated": "2026-12-03T13:00:00+09:00", "running": True, "servers": shown}))

    Monitor().publish_widget(running=False)  # the keychain prompt was still open when the user quit

    data = json.loads(widget.path().read_text())
    assert data["servers"] == shown and not data["running"]
