---
name: verify-login-attempts
description: Exhaustively checks how Binjari's Prober attempts SSH logins (no keys when a password is stored, backoff after failures, Retry now restarting the backoff, and Retry never aborting a poll). Use before committing any change to src/binjari/probe.py (Prober._fetch, _client, retry_now, _drop, poll) or to Monitor.retry_now in src/binjari/app.py, or when asked whether Binjari can cause failed logins or fail2ban lockouts.
---

# Verify login attempts

Binjari promises in README.md, "Gentle on your servers", that it never piles failed logins onto a lab server: a server with a stored password is never offered SSH keys, and a failed server waits 1, 2, 4 ... up to 15 minutes before the next try unless the user clicks **Retry now** or changes the password. A break gets the user's IP banned by fail2ban. The risky part is concurrency: the poll thread's `Prober._fetch` waits on the network while an HTTP handler thread can run `Monitor.retry_now` → `Prober.retry_now`, and ordinary tests never hit those interleavings.

`verification/login_attempts.py` runs the **real** `Prober` against a fake paramiko client and a fake clock, over every combination of: the remembered failure (none; same settings at count 1, 2 or 4 with backoff running; count 1 with backoff over), an open live connection or not, the server's answer (login ok, refused, timeout; then command ok or session broken), and the user's action (nothing, Retry now, or a password change) between polls or at each point where `_fetch` waits on the network: entering `connect()`, right after login (`set_keepalive`), entering `exec_command()`, or while reading output. A second poll follows one second later. That is 660 scenarios; it runs in under a second.

## Properties

| ID | Plain statement | Harm if broken |
| --- | --- | --- |
| P1 keys-only-without-password | A login with a stored password never offers SSH keys or the agent, by searching for keys, by the agent, or by naming a key file (Binjari's own key, `sshkey.key_path()`, which the run creates in a throwaway data folder so every scenario covers that branch). | Each rejected key is a failed login in the server's auth log; fail2ban bans the user. |
| P2 backoff-honored | Failure #n waits min(60·2^(n-1), 900) s: 1, 2, 4 ... 15 minutes. The same settings are not tried again before that wait ends unless the user clicked Retry now or changed the password first. | Repeated failed logins every poll (10 s) trip fail2ban. |
| P3 retry-starts-over | After Retry now, a failure is failure #1 (60 s wait), never a count carried over from before the click. | Retry makes the wait longer instead of resetting it. |
| P4 poll-survives-retry | `Prober._fetch` never raises. | An escaping exception aborts the whole poll, so no server's status updates that round. |

## Run

From the repository root:

```sh
uv run python verification/login_attempts.py          # summary; exit 1 if any property is violated
uv run python verification/login_attempts.py --list   # also one line per scenario
```

For each violated property it prints the shortest scenario as numbered steps in the code's terms (`connect()` attempts, `client.close()`, what each poll shows).

### Expected result at the sync commit

```
660 scenarios, 0 with a violation
```

All four properties hold. Two findings from the first run were fixed in `probe.py`:

- **P3** (fixed): `_fetch` computed the new failure count from the copy of `self._failures` read before connecting, so a Retry now in between was ignored and the failure became #2 (120 s). It now reads the failure on record when the attempt fails.
- **P4** (fixed): `Prober.retry_now` closed the client while a poll on another thread could be using it; the next `exec_command` raised `AttributeError` (paramiko sets `_transport = None` on close), which `_fetch` does not catch, so `Prober.poll` raised. `retry_now` now leaves connections alone: a failed server has none, and a live one is healthy.

Any violation is new. `.github/workflows/build.yml` runs this check in the `test` job on every push.

## Reading a result

1. **A new violation.** Read the numbered steps. If each step is something the real code can do (open `src/binjari/probe.py` and follow it), it is a real bug in the change: report it with those steps, and do not weaken the property or the scenarios to make it pass.
2. **A modeling error.** If a step is impossible in real paramiko or in the app (for example the fake raises where paramiko returns), fix the fake in `verification/login_attempts.py` to match paramiko (check the installed source under `.venv/lib/python*/site-packages/paramiko/`) and say so.
4. **An intended behavior change** (say, a new backoff rule). Update the property in the script's docstring and checks and this table together, and show the old property failing on the new code so the edit is visibly deliberate.

## Prove the check still bites

After editing the script, break the real code on purpose, run, and revert:

- P1: in `Prober._client`, change `use_keys = not password` to `use_keys = True`. Expect P1 violated.
- P1 (key file): in `Prober._client`, drop `use_keys and` from the `key_filename=` test, so the key is named even with a password. Expect P1 violated in 228 scenarios.
- P2: in `Prober._fetch`, change the backoff test `if failure and failure.key == key and time.monotonic() < failure.retry_at:` to `if False:`. Expect P2 violated.
- P2 (wait length): set `RETRY_BASE_S = 0` at the top of `probe.py`. Expect P2 violated with "failure #1 waits 0s, not 60s".
- P3: in `Prober._fetch`'s `except` block, delete the line `failure = self._failures.get(server.alias)`. Expect P3 violated (failure #2 after Retry now).
- P4: in `Prober.retry_now`, add `self._drop(alias)` after `self._failures.pop(alias, None)`. Expect P4 violated (`AttributeError`).

Revert with `git checkout -- src/binjari/probe.py` and confirm the run is back to the expected result.

## Scope and assumptions

- Verifies the real `Prober` code for one server; servers run in separate pool threads with separate dict keys, so one is representative.
- The user's actions run at the network waits in `_fetch`, the only places another thread gets a meaningful turn. Interleavings inside the pure-Python lines between those waits are not explored.
- Time is two polls one second apart; backoff lengths come from `RETRY_BASE_S` and `RETRY_MAX_S` in `probe.py`.
- Not covered: the keychain (`inventory.load_passwords`; Monitor stops polling every server when it is refused, covered by `tests/test_app.py`), `Prober._forget` on server removal, real network timeouts, and `parse_status`.
- The fake follows paramiko 5.1.0 (the version in `uv.lock`). If `uv.lock` moves paramiko, recheck `SSHClient.close`, `SSHClient.exec_command`, and reading a closed channel against the new source.

## Coverage and sync

| Check | Code it describes |
| --- | --- |
| P1 | `src/binjari/probe.py`: `Prober._client` (`use_keys`, `client.connect(...)`) |
| P2 | `src/binjari/probe.py`: `Prober._fetch` (backoff test, `_Failure` record), `RETRY_BASE_S`, `RETRY_MAX_S` |
| P3 | `src/binjari/probe.py`: `Prober._fetch` (count read in the `except` block), `Prober.retry_now`; `src/binjari/app.py`: `Monitor.retry_now` |
| P4 | `src/binjari/probe.py`: `Prober._fetch` (except clause), `Prober.retry_now`, `Prober._drop`, `Prober.poll` |

**Sync commit: `91aa62b`.** At this commit the script describes the code above. Before trusting a pass, run `git log --oneline 91aa62b..HEAD -- src/binjari/probe.py src/binjari/app.py`. If it lists commits, read their diffs against the table, update the script if the covered code changed, rerun, and only then move the sync commit here to the new `HEAD`.
