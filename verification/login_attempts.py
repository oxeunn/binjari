"""Exhaustive check of how binjari.probe.Prober attempts SSH logins.

    uv run python verification/login_attempts.py           # every scenario; exit 1 on a violation
    uv run python verification/login_attempts.py --list    # also print each scenario's outcome

Runs the real Prober (binjari/probe.py) against a fake paramiko client and a fake clock, with
Binjari's own key present in a throwaway data folder, over every combination of:

  * the failure Prober remembers before the poll: none, or a failure with the same server
    settings at count 1, 2 or 4 whose backoff is still running, or count 1 whose backoff ended,
    each either a refused login or a timeout;
  * whether a live connection with the same settings is already open;
  * what the server does on this poll: login succeeds, is refused, or times out; and once
    logged in, the command succeeds or the session breaks;
  * what the user does and when: nothing, "Retry now" (Monitor.retry_now -> Prober.retry_now),
    a password change, or a change of the computer's network (Monitor's network watch ->
    Prober.network_changed), either between polls or at each point where _fetch waits on the
    network: entering connect(), right after login, entering exec_command(), or while reading
    the command's output.

Then a second poll one second later. The user's actions run on their own thread in the app;
here they run at exactly those waiting points, which is where another thread can get in
between _fetch's steps (everything else in _fetch is quick Python under the GIL).

Properties, from the promises in README.md "Gentle on your servers":

  P1 keys-only-without-password  A login with a stored password never offers SSH keys or the agent,
                                 whether by searching for them, by the agent, or by naming a key file.
  P2 backoff-honored             A failure #n waits min(60 * 2^(n-1), 900) seconds: 1, 2,
                                 4 ... up to 15 minutes. The same settings are not tried again
                                 before that wait ends unless the user clicked Retry now,
                                 changed the password, or the network changed first; a network
                                 change never cuts short the wait after a refused login.
  P3 retry-starts-over           Retry now clears the backoff (Prober.retry_now pops the failure),
                                 so a failure recorded after the click is failure #1 and waits
                                 RETRY_BASE_S, never a count carried over from before the click.
  P4 poll-survives-retry         _fetch never raises: an escaping exception aborts the whole poll,
                                 so no server's status updates that round.
  P5 network-change-reconnects   After the network changes, the next poll that starts never runs a
                                 command on a connection opened before the change, and tries a
                                 server whose failure was not a refused login without waiting.

The fake follows paramiko 5.1: SSHClient.close() sets _transport to None, so a later
exec_command() raises AttributeError; reading a closed channel returns b"".
"""

from __future__ import annotations

import itertools
import os
import socket
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["BINJARI_HOME"] = tempfile.mkdtemp(prefix="binjari-verification-")

import paramiko  # noqa: E402

from binjari import probe  # noqa: E402
from binjari.inventory import Server  # noqa: E402
from binjari.sshkey import key_path  # noqa: E402

# Binjari's own key exists here, so every scenario covers the branch that would offer it.
key_path().write_text("not a key; _client only tests whether the file is there\n")

SERVER = Server("lab1", "192.0.2.10", "alice", 22)
OLD_PW, NEW_PW = "old-pw", "new-pw"
T0 = 10_000.0
OUTPUT = "##GPU\n0, GPU-a, NVIDIA A100, 0, 5, 81920, 30\n##APPS\n##SYS\n0.1\n8\n100 50\n1000 500\n"

POINTS = ["between-polls", "connect-entry", "after-login", "exec-entry", "reading-output"]
PRIOR = ["none"] + [f"{p} {cause}" for p in ("backoff c1", "backoff c2", "backoff c4", "expired c1")
                    for cause in ("refused", "timeout")]
CONNECT = ["ok", "refused", "timeout"]
EXEC = ["ok", "session-broken"]
ACTIONS = ["none"] + [f"{a}@{p}" for a in ("retry", "password", "network") for p in POINTS]


@dataclass
class World:
    clock: float = T0
    connect: str = "ok"
    exec: str = "ok"
    action: str = "none"
    point: str = ""
    fired: bool = False
    password: str = OLD_PW
    prober: probe.Prober | None = None
    attempts: list[dict] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    retried_at_event: int | None = None  # index into events when Retry ran
    acted_before_attempt: int | None = None  # how many attempts had happened when the user acted
    networks: int = 0  # network changes so far
    stale_uses: list[str] = field(default_factory=list)  # P5: commands on a connection from an old network
    poll_network: int = 0  # networks when the current poll started

    def at(self, point: str) -> None:
        """A network wait in _fetch: the user's action may run here, as another thread would."""
        if self.fired or self.point != point or self.action == "none":
            return
        self.fired = True
        self.acted_before_attempt = len(self.attempts)
        if self.action == "retry":
            self.events.append(f"user clicks Retry now ({point})")
            self.retried_at_event = len(self.events)
            self.prober.retry_now(SERVER.alias)
        elif self.action == "network":
            self.events.append(f"the network changes ({point})")
            self.networks += 1
            self.prober.network_changed()
        else:
            self.events.append(f"user changes the password ({point})")
            self.password = NEW_PW


W = World()


class FakeChannelFile:
    def __init__(self, client):
        self.client = client

    def read(self):
        W.at("reading-output")
        if self.client._transport is None:
            return b""  # paramiko: a closed channel reads as end of stream
        if W.exec == "session-broken":
            raise paramiko.SSHException("SSH session not active")
        return OUTPUT.encode()


class FakeTransport:
    def __init__(self):
        self.active = True

    def is_active(self):
        return self.active

    def set_keepalive(self, _):
        W.at("after-login")

    def close(self):
        self.active = False


class FakeSSHClient:
    def __init__(self):
        self._transport = None
        self.network = W.networks  # the network it was opened on

    def set_missing_host_key_policy(self, _):
        pass

    def connect(self, hostname, port=22, username=None, password=None, key_filename=None,
                look_for_keys=True, allow_agent=True, **_):
        W.at("connect-entry")
        # Naming a key file offers that key, exactly like searching for keys does.
        W.attempts.append({"t": W.clock, "password": password,
                           "keys": look_for_keys or bool(key_filename), "agent": allow_agent})
        W.events.append(f"connect() attempt at t={W.clock - T0:+.0f}s with "
                        f"{'password ' + repr(password) if password else 'keys'} -> {W.connect}")
        if W.connect == "refused":
            raise paramiko.AuthenticationException("Authentication failed.")
        if W.connect == "timeout":
            raise socket.timeout("timed out")
        self._transport = FakeTransport()

    def get_transport(self):
        return self._transport

    def exec_command(self, command, timeout=None):
        W.at("exec-entry")
        if self.network < W.poll_network:
            W.stale_uses.append("ran the command on a connection opened before the network changed")
        chan = self._transport.open_session  # AttributeError when closed, as in paramiko
        return None, FakeChannelFile(self), None

    def close(self):
        if self._transport is None:
            return
        self._transport.close()
        self._transport = None
        W.events.append("client.close()")


FakeTransport.open_session = lambda self, timeout=None: None
probe.paramiko.SSHClient = FakeSSHClient
probe.time.monotonic = lambda: W.clock


def key(password):
    return (SERVER.hostname, SERVER.port, SERVER.user, password)


def run(prior: str, live: bool, connect: str, exec_: str, action: str) -> list[str]:
    """One scenario. Returns the violated properties, each with its explanation."""
    global W
    kind, _, point = action.partition("@")
    W = World(connect=connect, exec=exec_, action=kind, point=point)
    prober = W.prober = probe.Prober()
    if prior != "none":
        state, count, cause = prior.replace(" c", " ").split()
        retry_at = T0 + (30 if state == "backoff" else -30)
        prober._failures[SERVER.alias] = probe._Failure(key(OLD_PW), int(count), retry_at, "earlier failure",
                                                        network=0, refused=cause == "refused")
        W.events.append(f"Prober remembers failure #{count} ({cause}), next retry at t={retry_at - T0:+.0f}s")
    if live:
        client = FakeSSHClient()
        client._transport = FakeTransport()
        prober._connections[SERVER.alias] = probe._Connection(key(OLD_PW), 0, client)
        W.events.append("a logged-in connection with the same settings is open")

    violations: list[str] = []
    for n in (1, 2):
        if n == 2:
            W.clock = T0 + 1
            if W.retried_at_event is None and not W.fired:
                W.at("between-polls")  # an action before poll 2 starts
            W.connect, W.exec = "ok", "ok"
        before = len(W.attempts)
        failure_before = prober._failures.get(SERVER.alias)
        W.poll_network = W.networks
        W.events.append(f"poll {n} starts at t={W.clock - T0:+.0f}s")
        try:
            [status] = prober.poll([SERVER], {SERVER.alias: W.password})
            W.events.append(f"poll {n} shows: {status.error or 'OK'}")
        except Exception as exc:  # noqa: BLE001
            status = None
            W.events.append(f"poll {n} raised {type(exc).__name__}: {exc}")
            violations.append(f"P4 poll-survives-retry: poll {n} raised {type(exc).__name__}: {exc}")
        attempted = len(W.attempts) > before

        failure_after = prober._failures.get(SERVER.alias)
        if failure_after and failure_after is not failure_before:  # recorded by this poll
            wait = failure_after.retry_at - W.clock
            expected = min(60 * 2 ** (failure_after.count - 1), 900)  # the README's promise, not probe's constants
            if abs(wait - expected) > 1e-6:
                violations.append(f"P2 backoff-honored: failure #{failure_after.count} waits {wait:.0f}s, "
                                  f"not {expected}s (1, 2, 4 ... 15 minutes)")
        if W.retried_at_event is not None and failure_after and failure_after.count != 1:
            violations.append(f"P3 retry-starts-over: after Retry now the backoff resumed at failure #{failure_after.count} "
                              f"instead of starting over")
        # The user's action excuses an attempt only if it came before that attempt, and a network
        # change never excuses retrying a refused login.
        user_acted_first = W.acted_before_attempt is not None and W.acted_before_attempt <= len(W.attempts) - 1
        excused = user_acted_first and not (W.action == "network" and failure_before and failure_before.refused)
        if (attempted and failure_before and failure_before.key == key(W.attempts[-1]["password"])
                and W.attempts[-1]["t"] < failure_before.retry_at and not excused):
            what = "after the network changed" if user_acted_first else "with nothing from the user"
            violations.append(f"P2 backoff-honored: tried again during a refused login's backoff {what}"
                              if failure_before.refused and user_acted_first else
                              f"P2 backoff-honored: tried again during backoff {what}")
        if (W.action == "network" and W.poll_network > 0 and failure_before and not failure_before.refused
                and not attempted):
            violations.append("P5 network-change-reconnects: after the network changed, a server that had "
                              "timed out still waited out its backoff")
    for use in W.stale_uses:
        violations.append(f"P5 network-change-reconnects: {use}")
    for a in W.attempts:
        if a["password"] and (a["keys"] or a["agent"]):
            violations.append("P1 keys-only-without-password: offered keys despite a stored password")
    return violations


def main() -> int:
    show = "--list" in sys.argv
    total = bad = 0
    seen: dict[str, tuple] = {}
    for prior, live, connect, exec_, action in itertools.product(PRIOR, (False, True), CONNECT, EXEC, ACTIONS):
        total += 1
        violations = run(prior, live, connect, exec_, action)
        scenario = (prior, "live connection" if live else "no connection", f"connect {connect}", f"command {exec_}", action)
        if show:
            print(("FAIL " if violations else "ok   ") + " | ".join(scenario))
        if violations:
            bad += 1
            for v in violations:
                prop = v.split(":")[0]
                if prop not in seen or len(W.events) < len(seen[prop][1]):
                    seen[prop] = (scenario, list(W.events), v)
    print(f"{total} scenarios, {bad} with a violation")
    for prop, (scenario, events, v) in sorted(seen.items()):
        print(f"\n{prop} violated. Shortest example: " + " | ".join(scenario))
        for i, e in enumerate(events, 1):
            print(f"  {i}. {e}")
        print(f"  -> {v}")
    return 1 if seen else 0


if __name__ == "__main__":
    sys.exit(main())
