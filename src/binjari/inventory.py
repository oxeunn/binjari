"""The server list and its passwords.

Servers live in <data dir>/ssh_config, in OpenSSH config format, so `ssh <alias>` can use the
same file. Passwords live in the operating system's keychain (macOS Keychain, Windows
Credential Manager) under the service "Binjari", one entry per alias; an alias without one
logs in with the user's SSH keys.
"""

from __future__ import annotations

import getpass
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import keyring
import keyring.errors
import paramiko

SERVICE = "Binjari"

ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$")
USER_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]{0,31}$")


class InventoryError(ValueError):
    """A request to change the inventory is invalid or failed."""


@dataclass(frozen=True)
class Server:
    alias: str
    hostname: str
    user: str
    port: int


def data_dir() -> Path:
    """Where the server list and logs live. BINJARI_HOME overrides it (tests, portable use)."""
    if override := os.environ.get("BINJARI_HOME"):
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Binjari"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Binjari"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "binjari"


def ssh_config_path() -> Path:
    return data_dir() / "ssh_config"


def ensure_config() -> None:
    """Create an empty server list on the first run. Safe to call on every start."""
    path = ssh_config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Servers shown by Binjari, in OpenSSH config format. Add them from the app or by hand.\n"
                        "# Passwords never go here; they live in your system keychain.\n",
                        encoding="utf-8", newline="\n")


def load_servers() -> list[Server]:
    config = paramiko.SSHConfig.from_path(str(ssh_config_path()))
    servers = []
    for alias in sorted(config.get_hostnames()):
        if any(ch in alias for ch in "*?!"):
            continue
        entry = config.lookup(alias)
        servers.append(Server(
            alias=alias,
            hostname=entry.get("hostname", alias),
            user=entry.get("user", getpass.getuser()),
            port=int(entry.get("port", 22)),
        ))
    return servers


# Keychain reads can prompt or be slow, so each alias is read once and then kept in memory.
_passwords: dict[str, str | None] = {}
_passwords_lock = threading.Lock()


def load_passwords(aliases: list[str]) -> dict[str, str]:
    with _passwords_lock:
        for alias in aliases:
            if alias not in _passwords:
                try:
                    _passwords[alias] = keyring.get_password(SERVICE, alias)
                except keyring.errors.KeyringError as exc:
                    raise InventoryError(f"could not read the password for {alias} from the keychain: {exc}") from exc
        return {a: p for a in aliases if (p := _passwords.get(a))}


def set_password(alias: str, password: str) -> None:
    """Store the password; an empty one removes it, so the server falls back to SSH keys."""
    try:
        if password:
            keyring.set_password(SERVICE, alias, password)
        else:
            _delete_password(alias)
    except keyring.errors.KeyringError as exc:
        raise InventoryError(f"could not store the password in the keychain: {exc}") from exc
    with _passwords_lock:
        _passwords[alias] = password or None


def _delete_password(alias: str) -> None:
    try:
        keyring.delete_password(SERVICE, alias)
    except keyring.errors.PasswordDeleteError:
        pass  # there was none


def add_server(alias: str, hostname: str, user: str, port: int, password: str) -> Server:
    if not ALIAS_RE.match(alias):
        raise InventoryError("alias may use letters, digits, '.', '_' and '-' only")
    if not HOSTNAME_RE.match(hostname):
        raise InventoryError("hostname looks invalid")
    if not USER_RE.match(user):
        raise InventoryError("user name looks invalid")
    if not 1 <= port <= 65535:
        raise InventoryError("port must be 1-65535")
    if alias in {s.alias for s in load_servers()}:
        raise InventoryError(f"{alias} already exists")
    block = f"\nHost {alias}\n    HostName {hostname}\n    User {user}\n"
    if port != 22:
        block += f"    Port {port}\n"
    with ssh_config_path().open("a", encoding="utf-8", newline="\n") as f:
        f.write(block)
    if password:
        set_password(alias, password)
    return Server(alias, hostname, user, port)


def remove_server(alias: str) -> None:
    if alias not in {s.alias for s in load_servers()}:
        raise InventoryError(f"{alias} does not exist")
    path = ssh_config_path()
    kept: list[str] = []
    skipping = False
    for line in path.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words and words[0].lower() == "host":
            skipping = words[1:] == [alias]
        if not skipping:
            kept.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip("\n") + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    set_password(alias, "")
