"""Collect GPU, CPU, RAM, and disk status over SSH, keeping one connection per server."""

from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime

import logging

import paramiko

from binjari import sshkey
from binjari.inventory import Server

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 8
COMMAND_TIMEOUT_S = 30
FREE_GPU_MAX_MIB = 1024
FREE_GPU_MAX_UTIL_PCT = 10
MIN_USER_MIB = 100
HISTORY_SAMPLES = 60
RETRY_BASE_S = 60
RETRY_MAX_S = 900

REMOTE_SCRIPT = r"""
echo '##GPU'
nvidia-smi --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits 2>/dev/null
echo '##APPS'
nvidia-smi --query-compute-apps=gpu_uuid,pid,used_memory --format=csv,noheader,nounits 2>/dev/null |
  while IFS=', ' read -r uuid pid mem; do echo "$uuid,$pid,$mem,$(ps -o user:32=,args= -p "$pid" 2>/dev/null | cut -c1-500)"; done
echo '##SYS'
cut -d' ' -f1 /proc/loadavg
nproc
free -m | awk '/^Mem:/{print $2, $7}'
df -Pk "$HOME" | awk 'NR==2{print $2, $4}'
"""


@dataclass(frozen=True)
class GpuProcess:
    pid: int
    mem_mib: int
    command: str  # argv with the program shortened to its file name, e.g. "python train.py --cfg a.yaml"


@dataclass(frozen=True)
class GpuUser:
    user: str
    mem_mib: int
    processes: tuple[GpuProcess, ...]  # largest first


@dataclass(frozen=True)
class Gpu:
    index: int
    name: str
    util_pct: int
    mem_used_mib: int
    mem_total_mib: int
    temp_c: int
    users: tuple[GpuUser, ...]  # largest first
    free: bool
    util_history: tuple[int, ...] = ()


@dataclass(frozen=True)
class Status:
    alias: str
    hostname: str
    user: str
    port: int
    fetched_at: str
    error: str | None = None
    gpus: tuple[Gpu, ...] = ()
    load1: float = 0.0
    cores: int = 0
    mem_total_mib: int = 0
    mem_avail_mib: int = 0
    disk_total_kib: int = 0
    disk_free_kib: int = 0


def _int(text: str) -> int:
    try:
        return int(float(text))
    except ValueError:
        return 0


def _short_command(args: str, user: str) -> str:
    """Drop the program's directory and write the owner's home as ~/:
    "/opt/conda/bin/python /home/alice/x/train.py" -> "python ~/x/train.py"."""
    if "from multiprocessing." in args:  # DataLoader and other workers differ only in pipe numbers
        return "(multiprocessing worker)"
    program, _, rest = args.strip().partition(" ")
    if user:
        rest = rest.replace(f"/home/{user}/", "~/")
    return f"{program.rsplit('/', 1)[-1]} {rest}".strip()


def parse_status(server: Server, output: str) -> Status:
    sections: dict[str, list[str]] = {}
    current = ""
    for line in output.splitlines():
        if line.startswith("##"):
            current = line[2:]
            sections[current] = []
        elif line.strip() and current:
            sections[current].append(line.strip())

    usage: dict[str, dict[str, list[GpuProcess]]] = {}
    for line in sections.get("APPS", []):
        uuid, pid, mem, owner = (line.split(",", 3) + [""] * 4)[:4]
        user, command = (owner.split(None, 1) + ["", ""])[:2]  # ps prints "user args"; args may hold commas
        usage.setdefault(uuid.strip(), {}).setdefault(user or "?", []).append(
            GpuProcess(pid=_int(pid), mem_mib=_int(mem), command=_short_command(command, user)))

    gpus = []
    notes = []  # nvidia-smi prints a sentence instead of rows when it cannot reach the driver
    for line in sections.get("GPU", []):
        fields = [f.strip() for f in line.split(",")]
        if len(fields) != 7 or not fields[0].isdigit():
            notes.append(line)
            continue
        index, uuid, name, util, used, total, temp = fields
        users = sorted((GpuUser(u, sum(p.mem_mib for p in procs), tuple(sorted(procs, key=lambda p: -p.mem_mib)))
                        for u, procs in usage.get(uuid, {}).items()), key=lambda g: -g.mem_mib)
        users = [u for u in users if u.mem_mib >= MIN_USER_MIB]
        util_pct, mem_used = _int(util), _int(used)
        gpus.append(Gpu(
            index=int(index), name=name.removeprefix("NVIDIA "), util_pct=util_pct,
            mem_used_mib=mem_used, mem_total_mib=_int(total), temp_c=_int(temp), users=tuple(users),
            free=mem_used < FREE_GPU_MAX_MIB and util_pct < FREE_GPU_MAX_UTIL_PCT,
        ))

    load1, cores, mem, disk = (sections.get("SYS", []) + ["0"] * 4)[:4]
    mem_total, mem_avail = (mem.split() + ["0", "0"])[:2]
    disk_total, disk_free = (disk.split() + ["0", "0"])[:2]
    return Status(
        alias=server.alias, hostname=server.hostname, user=server.user, port=server.port,
        fetched_at=datetime.now().isoformat(timespec="seconds"),
        error=f"nvidia-smi: {notes[0]}" if notes and not gpus else None,
        gpus=tuple(gpus), load1=float(load1), cores=_int(cores),
        mem_total_mib=_int(mem_total), mem_avail_mib=_int(mem_avail),
        disk_total_kib=_int(disk_total), disk_free_kib=_int(disk_free),
    )


def error_status(server: Server, message: str) -> Status:
    """A card that shows only this message."""
    return Status(alias=server.alias, hostname=server.hostname, user=server.user, port=server.port,
                  fetched_at=datetime.now().isoformat(timespec="seconds"), error=message)


@dataclass
class _Connection:
    key: tuple
    network: int  # Prober._network when it was opened; a later network cannot use it
    client: paramiko.SSHClient


@dataclass(frozen=True)
class _Failure:
    key: tuple  # server settings at the time; changing them (e.g. a new password) retries at once
    count: int
    retry_at: float  # time.monotonic()
    error: str
    network: int  # Prober._network at the attempt; a new network retries at once,
    refused: bool  # unless the server refused the login, which must wait it out on any network


@dataclass
class Prober:
    """Polls servers in parallel. Reuses each SSH connection until it breaks or the server's settings change."""

    _connections: dict[str, _Connection] = field(default_factory=dict)
    _failures: dict[str, _Failure] = field(default_factory=dict)
    _history: dict[tuple[str, int], deque[int]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _network: int = 0  # counts network changes (Wi-Fi, VPN, waking from sleep)

    def poll(self, servers: list[Server], passwords: dict[str, str]) -> list[Status]:
        with ThreadPoolExecutor(max_workers=max(1, len(servers))) as pool:
            statuses = list(pool.map(lambda s: self._fetch(s, passwords.get(s.alias)), servers))
        self._forget({s.alias for s in servers})
        return [self._with_history(st) for st in statuses]

    def _fetch(self, server: Server, password: str | None) -> Status:
        key = (server.hostname, server.port, server.user, password)
        network = self._network
        failure = self._failures.get(server.alias)
        if self._still_counts(failure, key, network) and time.monotonic() < failure.retry_at:
            wait = int(failure.retry_at - time.monotonic())
            return error_status(server, f"Unreachable: {failure.error} (next retry in {wait}s)")
        try:
            client = self._client(server, password, key, network)
            _stdin, stdout, _stderr = client.exec_command(REMOTE_SCRIPT, timeout=COMMAND_TIMEOUT_S)
            status = parse_status(server, stdout.read().decode(errors="replace"))
        except (paramiko.SSHException, OSError, EOFError) as exc:
            self._drop(server.alias)
            # Count from the failure on record now, not the copy read before connecting: a
            # Retry now in between cleared it, and the backoff must start over.
            failure = self._failures.get(server.alias)
            count = failure.count + 1 if self._still_counts(failure, key, network) else 1
            delay = min(RETRY_BASE_S * 2 ** (count - 1), RETRY_MAX_S)
            error = f"{type(exc).__name__}: {exc}"
            self._failures[server.alias] = _Failure(key, count, time.monotonic() + delay, error, network,
                                                    refused=isinstance(exc, paramiko.AuthenticationException))
            return error_status(server, f"Unreachable: {error} (next retry in {delay}s)")
        except Exception as exc:  # odd output from one server must not stop the others' polls
            log.exception("reading %s failed", server.alias)
            return error_status(server, f"Could not read status: {type(exc).__name__}: {exc}")
        self._failures.pop(server.alias, None)
        return status

    @staticmethod
    def _still_counts(failure: _Failure | None, key: tuple, network: int) -> bool:
        """Whether a recorded failure still holds back this attempt and adds to its backoff."""
        return bool(failure and failure.key == key and (failure.refused or failure.network == network))

    def _client(self, server: Server, password: str | None, key: tuple, network: int) -> paramiko.SSHClient:
        with self._lock:
            conn = self._connections.get(server.alias)
        transport = conn.client.get_transport() if conn else None
        if conn and conn.key == key and conn.network == network and transport and transport.is_active():
            return conn.client
        self._drop(server.alias)
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        # With a stored password, skip key attempts: each failed key counts as a failed login
        # in the server's auth log and can trip fail2ban.
        use_keys = not password
        own_key = sshkey.key_path()
        client.connect(server.hostname, port=server.port, username=server.user, password=password,
                       key_filename=str(own_key) if use_keys and own_key.exists() else None,
                       look_for_keys=use_keys, allow_agent=use_keys,
                       timeout=CONNECT_TIMEOUT_S, auth_timeout=CONNECT_TIMEOUT_S, banner_timeout=CONNECT_TIMEOUT_S)
        client.get_transport().set_keepalive(30)
        with self._lock:
            self._connections[server.alias] = _Connection(key, network, client)
        return client

    def network_changed(self) -> None:
        """The computer's network changed: reconnect every server at the next poll, and retry the
        ones that failed now instead of after their backoff, except refused logins.

        Only counts: closing a connection here could break a poll using it on another thread."""
        self._network += 1

    def retry_now(self, alias: str) -> None:
        """Forget a server's failures so the next poll connects at once.

        Leaves the connection alone: a failed server has none (_fetch drops it), and a live one
        may be in use by a poll on another thread, where closing it would break that poll."""
        self._failures.pop(alias, None)

    def _drop(self, alias: str) -> None:
        with self._lock:
            conn = self._connections.pop(alias, None)
        if conn:
            conn.client.close()

    def _forget(self, live_aliases: set[str]) -> None:
        for alias in set(self._failures) - live_aliases:
            del self._failures[alias]
        for alias in set(self._connections) - live_aliases:
            self._drop(alias)
        for key in [k for k in self._history if k[0] not in live_aliases]:
            del self._history[key]

    def _with_history(self, status: Status) -> Status:
        gpus = []
        for g in status.gpus:
            samples = self._history.setdefault((status.alias, g.index), deque(maxlen=HISTORY_SAMPLES))
            samples.append(g.util_pct)
            gpus.append(replace(g, util_history=tuple(samples)))
        return replace(status, gpus=tuple(gpus))
