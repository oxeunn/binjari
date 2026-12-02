"""The server list and its passwords.

Servers live in <data dir>/ssh_config, in OpenSSH config format, so `ssh <alias>` can use the
same file; the app shows them in the file's order. Passwords live in the operating system's
keychain (macOS Keychain, Windows Credential Manager) as one entry, service "Binjari", account
"passwords", holding {alias: password} as JSON. One entry means one access prompt after an
update instead of one per server. An alias without a password logs in with a key instead:
Binjari's own (see sshkey.py) or the user's.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import keyring
import keyring.errors
import paramiko

SERVICE = "Binjari"
ACCOUNT = "passwords"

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


# Every edit of ssh_config reads, changes, and writes it while holding this lock, and writes by
# replacing the whole file at once, so requests on other threads never lose, revive, or
# duplicate a server, and the poll never reads a half-written list. verification/tla checks
# that both parts are needed.
_edit_lock = threading.RLock()


def _write_atomic(path: Path, text: str) -> None:
    """Write a temporary file beside `path`, then swap it in: a reader sees the old or the new list."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ssh_config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows refuses while another thread has the file open
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def ensure_config() -> None:
    """Create an empty server list on the first run. Safe to call on every start."""
    path = ssh_config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Servers shown by Binjari, in OpenSSH config format. Add them from the app or by hand.\n"
                        "# Passwords never go here; they live in your system keychain.\n",
                        encoding="utf-8", newline="\n")


def _plain_alias(host_line: str) -> str | None:
    """The alias of a `Host name` line, or None for patterns and multi-name lines."""
    words = host_line.split()
    if len(words) == 2 and words[0].lower() == "host" and not any(ch in words[1] for ch in "*?!"):
        return words[1]
    return None


def load_servers() -> list[Server]:
    """Every plain `Host` entry, in the order the file lists them."""
    path = ssh_config_path()
    config = paramiko.SSHConfig.from_path(str(path))
    aliases = [a for line in path.read_text(encoding="utf-8").splitlines() if (a := _plain_alias(line))]
    servers = []
    for alias in dict.fromkeys(aliases):
        entry = config.lookup(alias)
        servers.append(Server(
            alias=alias,
            hostname=entry.get("hostname", alias),
            user=entry.get("user", getpass.getuser()),
            port=int(entry.get("port", 22)),
        ))
    return servers


class KeychainUnavailable(InventoryError):
    """The keychain refused or failed; servers stay unpolled until the user retries."""


# The keychain is read once and kept in memory. A refusal is remembered too, so a "Deny" in
# the access prompt is not asked again every poll; retry_keychain() clears it.
_cache: dict[str, str] | None = None
_refusal: str | None = None
_lock = threading.Lock()


def _read_keychain(aliases: list[str]) -> dict[str, str]:
    raw = keyring.get_password(SERVICE, ACCOUNT)
    if raw is not None:
        return {str(k): str(v) for k, v in json.loads(raw).items() if v}
    # Version 1.0.0 kept one entry per alias; fold them into the single entry once.
    legacy = {a: p for a in aliases if (p := keyring.get_password(SERVICE, a))}
    if legacy:
        keyring.set_password(SERVICE, ACCOUNT, json.dumps(legacy))
        for alias in legacy:
            _delete(alias)
    return legacy


def _delete(account: str) -> None:
    try:
        keyring.delete_password(SERVICE, account)
    except keyring.errors.PasswordDeleteError:
        pass  # there was none


def load_passwords(aliases: list[str]) -> dict[str, str]:
    """Passwords for these aliases. Raises KeychainUnavailable while the keychain is refused."""
    global _cache, _refusal
    if not aliases:
        return {}  # nothing to look up, so no keychain prompt before the first server is added
    with _lock:
        if _refusal:
            raise KeychainUnavailable(_refusal)
        if _cache is None:
            try:
                _cache = _read_keychain(aliases)
            except (keyring.errors.KeyringError, ValueError) as exc:
                _refusal = f"Keychain access failed or was denied ({exc}). Click Retry now to ask again."
                raise KeychainUnavailable(_refusal) from exc
        return {a: _cache[a] for a in aliases if a in _cache}


def retry_keychain() -> None:
    """Forget a refusal so the next poll asks the keychain again."""
    global _cache, _refusal
    with _lock:
        _cache, _refusal = None, None


def set_password(alias: str, password: str) -> None:
    """Store the password; an empty one removes it, so the server falls back to SSH keys."""
    global _cache
    current = load_passwords([s.alias for s in load_servers()])
    with _lock:
        updated = {**(_cache or current)}
        if password:
            updated[alias] = password
        else:
            updated.pop(alias, None)
        try:
            if updated:
                keyring.set_password(SERVICE, ACCOUNT, json.dumps(updated))
            else:
                _delete(ACCOUNT)
        except keyring.errors.KeyringError as exc:
            raise InventoryError(f"could not store the password in the keychain: {exc}") from exc
        _cache = updated


def reorder_servers(aliases: list[str]) -> None:
    """Rewrite ssh_config so plain Host blocks follow this order. Pattern blocks such as
    `Host *` keep their place, since ssh applies the first value it finds."""
    with _edit_lock:
        _reorder_servers(aliases)


def _reorder_servers(aliases: list[str]) -> None:
    path = ssh_config_path()
    blocks: list[list[str]] = [[]]  # blocks[0] holds whatever comes before the first Host line
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.split()[:1] and line.split()[0].lower() == "host":
            blocks.append([])
        blocks[-1].append(line)
    plain = {a: b for b in blocks[1:] if (a := _plain_alias(b[0]))}
    if sorted(aliases) != sorted(plain):
        raise InventoryError("the new order must list every server exactly once")
    queue = iter(plain[a] for a in aliases)
    ordered = [blocks[0]] + [next(queue) if _plain_alias(b[0]) else b for b in blocks[1:]]
    text = "\n".join(line for b in ordered for line in b)
    _write_atomic(path, re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n")


def validate_target(hostname: str, user: str, port: int) -> None:
    """Check what it takes to reach a server, with or without an alias for it."""
    if not HOSTNAME_RE.match(hostname):
        raise InventoryError("hostname looks invalid")
    if not USER_RE.match(user):
        raise InventoryError("user name looks invalid")
    if not 1 <= port <= 65535:
        raise InventoryError("port must be 1-65535")


def _validate(alias: str, hostname: str, user: str, port: int) -> None:
    if not ALIAS_RE.match(alias):
        raise InventoryError("alias may use letters, digits, '.', '_' and '-' only")
    validate_target(hostname, user, port)


def add_server(alias: str, hostname: str, user: str, port: int, password: str) -> Server:
    _validate(alias, hostname, user, port)
    block = f"\nHost {alias}\n    HostName {hostname}\n    User {user}\n"
    if port != 22:
        block += f"    Port {port}\n"
    with _edit_lock:
        if alias in {s.alias for s in load_servers()}:
            raise InventoryError(f"{alias} already exists")
        if password:  # first, so a refused keychain leaves no server behind without its password
            set_password(alias, password)
        path = ssh_config_path()
        _write_atomic(path, path.read_text(encoding="utf-8") + block)
    return Server(alias, hostname, user, port)


def remove_server(alias: str) -> None:
    with _edit_lock:
        _remove_server(alias)


def _remove_server(alias: str) -> None:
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
    _write_atomic(path, text)
    set_password(alias, "")


def update_server(old_alias: str, alias: str, hostname: str, user: str, port: int,
                  password: str | None) -> Server:
    """Change a server's alias, HostName, User, and Port in place, keeping its position and its
    other lines (such as ProxyJump). A password of None keeps the stored one, under the new
    alias if the server was renamed."""
    _validate(alias, hostname, user, port)
    with _edit_lock:
        existing = {s.alias for s in load_servers()}
        if old_alias not in existing:
            raise InventoryError(f"{old_alias} does not exist")
        if alias != old_alias and alias in existing:
            raise InventoryError(f"{alias} already exists")
        if password is None and alias != old_alias:
            password = load_passwords([old_alias]).get(old_alias, "")
        if password is not None:  # first, so a refused keychain leaves the file unchanged
            set_password(alias, password)
        path = ssh_config_path()
        blocks: list[list[str]] = [[]]
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.split()[:1] and line.split()[0].lower() == "host":
                blocks.append([])
            blocks[-1].append(line)
        settings = [f"    HostName {hostname}", f"    User {user}"] + ([f"    Port {port}"] if port != 22 else [])
        for i, block in enumerate(blocks[1:], 1):
            if _plain_alias(block[0]) == old_alias:
                body = block[1:]
                while body and not body[-1].strip():  # keep the blank lines between blocks
                    body.pop()
                gap = block[1 + len(body):]
                kept = [line for line in body
                        if not (line.split()[:1] and line.split()[0].lower() in ("hostname", "user", "port"))]
                blocks[i] = [f"Host {alias}"] + settings + kept + gap
        text = "\n".join(line for b in blocks for line in b)
        _write_atomic(path, re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n")
        if alias != old_alias:
            set_password(old_alias, "")
    return Server(alias, hostname, user, port)
