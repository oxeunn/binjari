import os
import subprocess

import paramiko
import pytest

from binjari import sshkey
from binjari.inventory import InventoryError

KEY_LINE = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample binjari"
OTHER_KEY = "ssh-rsa AAAAB3NzaC1yc2Eexample alice@laptop"


def test_the_key_is_made_once_and_paramiko_can_read_it(isolated):
    first = sshkey.public_key()
    second = sshkey.public_key()

    assert first == second
    assert first.startswith("ssh-ed25519 ") and first.endswith(" binjari")
    assert oct(sshkey.key_path().stat().st_mode & 0o777) == "0o600"
    assert paramiko.Ed25519Key.from_private_key_file(str(sshkey.key_path()))


def test_a_lost_public_file_comes_back_from_the_private_key(isolated):
    line = sshkey.public_key()
    public = sshkey.key_path().with_name(sshkey.key_path().name + ".pub")
    public.unlink()

    assert sshkey.public_key() == line


def run_install_command(home, key_line=KEY_LINE):
    subprocess.run(["sh", "-c", sshkey.authorized_keys_command(key_line)],
                   env={**os.environ, "HOME": str(home)}, check=True)
    return home / ".ssh" / "authorized_keys"


def test_installing_twice_leaves_one_key_and_tight_modes(isolated, tmp_path):
    home = tmp_path / "home"
    home.mkdir()

    run_install_command(home)
    keys = run_install_command(home)

    assert keys.read_text().splitlines() == [KEY_LINE]
    assert oct((home / ".ssh").stat().st_mode & 0o777) == "0o700"
    assert oct(keys.stat().st_mode & 0o777) == "0o600"


def test_a_file_without_a_final_newline_keeps_its_keys(isolated, tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "authorized_keys").write_text(OTHER_KEY)  # no trailing newline

    keys = run_install_command(home)

    assert keys.read_text() == f"{OTHER_KEY}\n{KEY_LINE}\n"


class FakeClient:
    """Records how install_key logs in. The class is the log, since paramiko.SSHClient() is
    called once per connection."""

    calls: list[dict] = []
    exit_status = 0
    stderr = b""
    fail_with_key = False

    def set_missing_host_key_policy(self, policy):
        pass

    def connect(self, hostname, **kwargs):
        FakeClient.calls.append({"hostname": hostname, **kwargs})
        if kwargs.get("key_filename") and FakeClient.fail_with_key:
            raise paramiko.AuthenticationException("Authentication failed.")

    def exec_command(self, command, timeout=None):
        FakeClient.calls[-1]["command"] = command
        channel = type("Channel", (), {"recv_exit_status": lambda self: FakeClient.exit_status})()
        return (None,
                type("Out", (), {"read": lambda self: b"", "channel": channel})(),
                type("Err", (), {"read": lambda self: FakeClient.stderr})())

    def close(self):
        pass


@pytest.fixture
def fake_ssh(monkeypatch):
    FakeClient.calls = []
    FakeClient.exit_status, FakeClient.stderr, FakeClient.fail_with_key = 0, b"", False
    monkeypatch.setattr(sshkey.paramiko, "SSHClient", FakeClient)
    return FakeClient


def test_install_uses_the_password_then_proves_the_key_works(isolated, fake_ssh):
    sshkey.install_key("192.0.2.10", "alice", 22, "s3cret")

    login, confirm = fake_ssh.calls
    assert (login["hostname"], login["port"], login["username"]) == ("192.0.2.10", 22, "alice")
    assert login["password"] == "s3cret"
    assert not login["look_for_keys"] and not login["allow_agent"] and not login.get("key_filename")
    assert sshkey.public_key() in login["command"]
    assert confirm["key_filename"] == str(sshkey.key_path())
    assert "password" not in confirm and not confirm["look_for_keys"] and not confirm["allow_agent"]


def test_a_failed_remote_command_is_reported_with_its_error(isolated, fake_ssh):
    fake_ssh.exit_status, fake_ssh.stderr = 1, b"Disk quota exceeded"

    with pytest.raises(InventoryError, match="Disk quota exceeded"):
        sshkey.install_key("192.0.2.10", "alice", 22, "s3cret")


def test_a_server_that_still_refuses_the_key_is_reported(isolated, fake_ssh):
    fake_ssh.fail_with_key = True

    with pytest.raises(InventoryError, match="did not accept"):
        sshkey.install_key("192.0.2.10", "alice", 22, "s3cret")
