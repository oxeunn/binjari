import json

import pytest

from binjari import inventory
from binjari.inventory import InventoryError, KeychainUnavailable


@pytest.fixture
def config():
    inventory.ensure_config()
    return inventory.ssh_config_path()


def aliases():
    return [s.alias for s in inventory.load_servers()]


def test_first_run_starts_with_no_servers(config):
    inventory.ensure_config()
    assert inventory.load_servers() == []


def test_add_and_remove_server_with_password(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 2222, "s3cret")

    assert inventory.load_servers() == [inventory.Server("lab1", "192.0.2.10", "alice", 2222)]
    assert inventory.load_passwords(["lab1"]) == {"lab1": "s3cret"}
    assert "s3cret" not in config.read_text()

    inventory.remove_server("lab1")
    assert inventory.load_servers() == []
    assert inventory.load_passwords(["lab1"]) == {}
    assert isolated.store == {}


def test_all_passwords_share_one_keychain_entry(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "one")
    inventory.add_server("lab2", "192.0.2.11", "alice", 22, "two")
    assert list(isolated.store) == [("Binjari", "passwords")]
    assert json.loads(isolated.store[("Binjari", "passwords")]) == {"lab1": "one", "lab2": "two"}


def test_moves_version_1_0_0_entries_into_one(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "")
    inventory.add_server("lab2", "192.0.2.11", "alice", 22, "")
    isolated.store = {("Binjari", "lab1"): "one", ("Binjari", "lab2"): "two"}
    inventory.retry_keychain()

    assert inventory.load_passwords(aliases()) == {"lab1": "one", "lab2": "two"}
    assert list(isolated.store) == [("Binjari", "passwords")]


def test_a_refused_keychain_is_not_asked_again_until_retry(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.retry_keychain()
    isolated.refuse = True
    reads = isolated.reads

    for _ in range(3):
        with pytest.raises(KeychainUnavailable):
            inventory.load_passwords(["lab1"])
    assert isolated.reads == reads + 1

    isolated.refuse = False
    inventory.retry_keychain()
    assert inventory.load_passwords(["lab1"]) == {"lab1": "s3cret"}


def test_empty_password_falls_back_to_ssh_keys(config):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.set_password("lab1", "")
    assert inventory.load_passwords(["lab1"]) == {}


def test_rejects_bad_input_and_duplicates(config):
    with pytest.raises(InventoryError):
        inventory.add_server("bad alias", "192.0.2.10", "alice", 22, "")
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "")
    with pytest.raises(InventoryError):
        inventory.add_server("lab1", "192.0.2.11", "alice", 22, "")


def test_servers_keep_the_file_order(config):
    for name in ("zeta", "Kappa", "alpha"):
        inventory.add_server(name, "192.0.2.10", "alice", 22, "")
    assert aliases() == ["zeta", "Kappa", "alpha"]


def test_reorder_keeps_pattern_blocks_in_place(config):
    inventory.add_server("one", "192.0.2.1", "alice", 22, "")
    with config.open("a") as f:
        f.write("\nHost *\n    ServerAliveInterval 30\n")
    inventory.add_server("two", "192.0.2.2", "alice", 2222, "")
    inventory.add_server("three", "192.0.2.3", "alice", 22, "")

    inventory.reorder_servers(["three", "one", "two"])

    assert aliases() == ["three", "one", "two"]
    hosts = [line for line in config.read_text().splitlines() if line.startswith("Host ")]
    assert hosts == ["Host three", "Host *", "Host one", "Host two"]
    assert inventory.load_servers()[2].port == 2222
    with pytest.raises(InventoryError):
        inventory.reorder_servers(["three", "one"])


def test_edit_server_keeps_position_other_lines_and_password(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.add_server("lab2", "192.0.2.11", "alice", 2222, "")
    config.write_text(config.read_text().replace("    HostName 192.0.2.10\n",
                                                 "    Hostname 192.0.2.10\n    ProxyJump gate\n"))

    inventory.update_server("lab1", "lab1", "192.0.2.20", "bob", 2200, None)
    assert inventory.load_servers()[0] == inventory.Server("lab1", "192.0.2.20", "bob", 2200)
    assert "ProxyJump gate" in config.read_text() and "192.0.2.10" not in config.read_text()
    assert inventory.load_passwords(["lab1"]) == {"lab1": "s3cret"}

    inventory.update_server("lab2", "lab2", "192.0.2.11", "alice", 22, "new")
    assert "Port 2222" not in config.read_text()
    assert inventory.load_passwords(["lab2"]) == {"lab2": "new"}


def test_rename_moves_the_password_and_keeps_the_order(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.add_server("lab2", "192.0.2.11", "alice", 22, "")

    inventory.update_server("lab1", "gpu1", "192.0.2.10", "alice", 22, None)
    assert aliases() == ["gpu1", "lab2"]
    assert json.loads(isolated.store[("Binjari", "passwords")]) == {"gpu1": "s3cret"}

    with pytest.raises(InventoryError):
        inventory.update_server("gpu1", "lab2", "192.0.2.10", "alice", 22, None)
    with pytest.raises(InventoryError):
        inventory.update_server("nope", "nope", "192.0.2.10", "alice", 22, None)
    assert aliases() == ["gpu1", "lab2"]


def test_edit_with_an_empty_password_switches_to_ssh_keys(config, isolated):
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.update_server("lab1", "lab1", "192.0.2.10", "alice", 2222, "")
    assert inventory.load_passwords(["lab1"]) == {}
    assert isolated.store == {}
