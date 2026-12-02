---
name: verify-ssh-config-edits
description: Model-checks (TLA+/TLC) concurrent edits of Binjari's server list, ssh_config, against lost, resurrected, or duplicated servers and polls that read a half-written file. Use before committing changes to add_server, remove_server, reorder_servers, load_servers, or set_password's callers in src/binjari/inventory.py, to how app.py serves requests or polls, or to Prober._forget, and when asked whether a server can vanish or reappear.
---

# Verify ssh_config edits

Every request to the app runs on its own thread (`ThreadingHTTPServer` in `src/binjari/app.py`), and the poll thread (`Monitor.run_forever` → `Monitor.poll_once` → `inventory.load_servers`) reads the same file every 10 seconds. The edits in `src/binjari/inventory.py` read the file, then write it, with no lock, and `Path.write_text` empties the file before writing. Two requests close together, a double click on **Add**, or two app windows can interleave those steps.

`verification/tla/SshConfigEdits.tla` models the file as the list of plain `Host` aliases and each edit as the steps the code takes; `verification/tla/MC.tla` fixes the scenario: the file lists `a, b` while the user adds `c`, adds `c` again, removes `a`, and drags the cards into the order `b, a`. TLC explores every interleaving of those requests with the poll thread.

## Properties

| Invariant | Plain statement | Harm if broken |
| --- | --- | --- |
| `NoDuplicate` | No alias is listed twice. | Two cards with one name; removing one leaves a ghost entry. |
| `NoLostServer` | A server whose add succeeded is still listed when everything finishes. | The user's new server silently disappears. |
| `NoResurrectedServer` | A server whose removal succeeded is not listed again. | A deleted server comes back (with no password, so it is tried with SSH keys). |
| `PollSeesEveryServer` | The poll never reads a list missing a server nobody removed. | `Prober._forget` drops that server's failure record, so its backoff resets and a failing server can be retried at once, against README's "Gentle on your servers". |

## Run

```sh
verification/tla/check.sh                          # the code as it is (current.cfg)
verification/tla/check.sh fixed                    # the proposed fix
verification/tla/check.sh current NoLostServer     # one invariant, for its own shortest trace
```

The script needs a JDK (it finds Homebrew's `openjdk` if `java` on `PATH` is only the macOS stub) and downloads TLA+ tools v1.7.4 once into `verification/.tools/` (git-ignored), checking size and SHA-256. Each run takes a few seconds.

Read every result with the pstack `/statechart` skill: it turns each invariant violation into its shortest path in plain words, and draws the state chart when a check passes.

### Expected results at the sync commit

| Config | Meaning | Result |
| --- | --- | --- |
| `current.cfg` | the code: `LOCKED = FALSE`, `ATOMIC_WRITE = FALSE` | all four invariants violated (findings below) |
| `lock-only.cfg` | one lock around each edit, `write_text` kept | `PollSeesEveryServer` violated, the rest pass |
| `atomic-only.cfg` | write a temp file then `os.replace`, no lock | `NoDuplicate`, `NoLostServer`, `NoResurrectedServer` violated |
| `fixed.cfg` | both | no error (528 distinct states) |

Findings in the current code, as TLC's shortest traces in the code's terms:

1. **Duplicate.** Two `add_server("c")` calls both run `load_servers()` and see no `c`; both `open("a")` and append, so `c` is listed twice.
2. **Lost add.** `reorder_servers` reads `a, b`; `add_server("c")` appends `c`; `reorder_servers` empties the file and writes `b, a`. `c` is gone though its add returned OK.
3. **Resurrected removal.** `remove_server("a")` and `reorder_servers` both read `a, b`; the remove writes `b`; the reorder then writes `b, a`. `a` is back.
4. **Poll reads an empty file.** `reorder_servers` calls `write_text`, which empties the file; the poll thread's `load_servers()` reads it in that instant and sees no servers, so `Prober._forget` drops every server's backoff and connection.

## When the covered code changes

1. Check whether the change touches the steps in the table below; if not, the model still holds.
2. If it implements the fix, set the constants in `current.cfg` to match what the code now does (for example `LOCKED = TRUE`, `ATOMIC_WRITE = TRUE`), rerun every invariant, and update "Expected results". A half fix shows up as the matching row above.
3. If it adds a new edit (say, renaming a server), add its steps as actions in `SshConfigEdits.tla`, one action per step another thread cannot interrupt, add a request to `MC.tla`, and confirm the model fails for it under `current.cfg` before trusting a pass.
4. A violation the code cannot actually produce means the model drifted from the code: fix the model's step to match the code, and say so. Never weaken an invariant to make it pass.

## Scope and assumptions

- Models the list of plain `Host` aliases only, not their HostName/User/Port lines or pattern blocks such as `Host *`.
- One scenario (`a, b` plus four requests) and one poller; TLC checks every interleaving of it, not every possible set of requests.
- Each file read and each `open("a")` append is one indivisible step; `load_servers` actually reads the file twice (`SSHConfig.from_path` and `read_text`), which the model treats as one read. A write between those two reads could pair a new alias with no HostName (paramiko then uses the alias as the host); not modeled.
- Not modeled: the keychain (`set_password`), the browser's request order, and file-system failures.

## Coverage and sync

| Model step | Code |
| --- | --- |
| `AddCheck`, `AddAppend` | `inventory.add_server`: `load_servers()` duplicate check; `ssh_config_path().open("a")` |
| `RemoveCheck`, `RemoveRead`, `Truncate`, `Write` | `inventory.remove_server`: `load_servers()`, `path.read_text()`, `path.write_text()` |
| `ReorderRead`, `Truncate`, `Write` | `inventory.reorder_servers`: `path.read_text()`, `path.write_text()` |
| `Poll` | `app.Monitor.poll_once` → `inventory.load_servers`; consequence in `probe.Prober._forget` |
| concurrency | `app.start_server`: `ThreadingHTTPServer`, `Monitor.run_forever` thread |

**Sync commit: `14baa93`.** At this commit the model describes the code above. Before trusting a result, run `git log --oneline 14baa93..HEAD -- src/binjari/inventory.py src/binjari/app.py src/binjari/probe.py`; read any listed diffs against this table, update the model if a covered step changed, rerun, and only then move the sync commit to the new `HEAD`.
