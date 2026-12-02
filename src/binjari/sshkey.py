"""Binjari's own SSH key, and installing it on a server.

One Ed25519 pair lives beside the server list, in <data dir>/id_ed25519 and id_ed25519.pub,
with no passphrase so the poll can use it unattended. It is Binjari's key, not the user's:
nothing under ~/.ssh is read or written. Installing it appends the public line to the
server's ~/.ssh/authorized_keys over a password login, which is then no longer needed.
"""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from binjari import probe
from binjari.inventory import InventoryError, data_dir

COMMENT = "binjari"

_lock = threading.Lock()


def key_path() -> Path:
    return data_dir() / "id_ed25519"


def _public_path() -> Path:
    return key_path().with_name(key_path().name + ".pub")


def _write(path: Path, content: bytes, mode: int) -> None:
    """Create the file with its final permissions, then swap it in whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.chmod(tmp, mode)  # os.fchmod is missing on Windows before Python 3.13
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def public_key() -> str:
    """Binjari's public key line, creating the pair on the first call."""
    with _lock:
        private, public = key_path(), _public_path()
        if not private.exists():
            key = Ed25519PrivateKey.generate()
            _write(private, key.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.OpenSSH,
                                              serialization.NoEncryption()), 0o600)
            public.unlink(missing_ok=True)  # it belonged to the key that is gone
        if not public.exists():
            key = serialization.load_ssh_private_key(private.read_bytes(), password=None)
            line = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                 serialization.PublicFormat.OpenSSH)
            _write(public, line + f" {COMMENT}\n".encode(), 0o644)
        return public.read_text(encoding="utf-8").strip()


def authorized_keys_command(key_line: str) -> str:
    """One POSIX sh command that leaves the key in ~/.ssh/authorized_keys exactly once,
    however often it runs and whatever the file looked like before."""
    return (
        "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys "
        "&& chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys || exit 1\n"
        f"grep -qxF '{key_line}' ~/.ssh/authorized_keys && exit 0\n"
        # $(...) drops the trailing newline, so a file that ends with one tests as empty here.
        '[ -s ~/.ssh/authorized_keys ] && [ -n "$(tail -c 1 ~/.ssh/authorized_keys)" ] '
        "&& echo >> ~/.ssh/authorized_keys\n"
        f"printf '%s\\n' '{key_line}' >> ~/.ssh/authorized_keys\n"
    )


def _connect(hostname: str, user: str, port: int, **auth) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(hostname, port=port, username=user, look_for_keys=False, allow_agent=False,
                   timeout=probe.CONNECT_TIMEOUT_S, auth_timeout=probe.CONNECT_TIMEOUT_S,
                   banner_timeout=probe.CONNECT_TIMEOUT_S, **auth)
    return client


def install_key(hostname: str, user: str, port: int, password: str) -> None:
    """Append Binjari's public key to the server's authorized_keys, logging in with the
    password, then prove the server accepts the key. Raises InventoryError on any failure."""
    where = f"{user}@{hostname}:{port}"
    line = public_key()
    try:
        client = _connect(hostname, user, port, password=password)
        try:
            _stdin, stdout, stderr = client.exec_command(authorized_keys_command(line),
                                                         timeout=probe.COMMAND_TIMEOUT_S)
            problem = stderr.read().decode(errors="replace").strip()
            status = stdout.channel.recv_exit_status()
        finally:
            client.close()
    except (paramiko.SSHException, OSError, EOFError) as exc:
        raise InventoryError(f"could not install the key on {where}: {type(exc).__name__}: {exc}") from exc
    if status != 0:
        raise InventoryError(f"could not write authorized_keys on {where} (exit {status})"
                             + (f": {problem}" if problem else ""))
    try:
        _connect(hostname, user, port, key_filename=str(key_path())).close()
    except (paramiko.SSHException, OSError, EOFError) as exc:
        raise InventoryError(f"installed the key, but the server did not accept it: "
                             f"{type(exc).__name__}: {exc}") from exc
