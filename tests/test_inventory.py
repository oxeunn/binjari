import pytest

from binjari import inventory
from binjari.inventory import InventoryError


def test_first_run_starts_with_no_servers():
    inventory.ensure_config()
    inventory.ensure_config()
    assert inventory.load_servers() == []


def test_add_and_remove_server_with_password(isolated):
    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 2222, "s3cret")

    assert inventory.load_servers() == [inventory.Server("lab1", "192.0.2.10", "alice", 2222)]
    assert inventory.load_passwords(["lab1"]) == {"lab1": "s3cret"}
    assert "s3cret" not in inventory.ssh_config_path().read_text()

    inventory.remove_server("lab1")
    assert inventory.load_servers() == []
    assert inventory.load_passwords(["lab1"]) == {}
    assert isolated.store == {}


def test_empty_password_falls_back_to_ssh_keys():
    inventory.ensure_config()
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "s3cret")
    inventory.set_password("lab1", "")
    assert inventory.load_passwords(["lab1"]) == {}


def test_rejects_bad_input_and_duplicates():
    inventory.ensure_config()
    with pytest.raises(InventoryError):
        inventory.add_server("bad alias", "192.0.2.10", "alice", 22, "")
    inventory.add_server("lab1", "192.0.2.10", "alice", 22, "")
    with pytest.raises(InventoryError):
        inventory.add_server("lab1", "192.0.2.11", "alice", 22, "")


def test_hand_written_entries_and_wildcards():
    inventory.ensure_config()
    with inventory.ssh_config_path().open("a") as f:
        f.write("Host *\n    ServerAliveInterval 30\n\nHost lab2\n    HostName lab2.example.org\n")
    [server] = inventory.load_servers()
    assert (server.alias, server.hostname, server.port) == ("lab2", "lab2.example.org", 22)
