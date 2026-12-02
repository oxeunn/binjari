"""Real threads editing ssh_config at once, as concurrent requests and the poll thread do.

verification/tla/SshConfigEdits.tla proves the design; this exercises the code itself.
"""
import threading

from binjari import inventory


def test_concurrent_adds_reorders_and_reads_keep_every_server():
    inventory.ensure_config()
    for name in ("a", "b"):
        inventory.add_server(name, "192.0.2.1", "alice", 22, "")
    added = [f"s{i}" for i in range(24)]
    start = threading.Barrier(len(added) + 3)
    bad_reads: list[list[str]] = []
    stop = threading.Event()

    def add(name):
        start.wait()
        inventory.add_server(name, "192.0.2.2", "alice", 22, "")

    def reorder():
        start.wait()
        for _ in range(40):
            current = [s.alias for s in inventory.load_servers()]
            try:
                inventory.reorder_servers(list(reversed(current)))
            except inventory.InventoryError:
                pass  # a server was added between the read and the call; the app refuses too

    def poll():
        start.wait()
        while not stop.is_set():
            seen = [s.alias for s in inventory.load_servers()]
            if not {"a", "b"} <= set(seen):
                bad_reads.append(seen)

    threads = [threading.Thread(target=add, args=(n,)) for n in added]
    threads += [threading.Thread(target=reorder), threading.Thread(target=reorder)]
    poller = threading.Thread(target=poll)
    for t in [*threads, poller]:
        t.start()
    for t in threads:
        t.join()
    stop.set()
    poller.join()

    final = [s.alias for s in inventory.load_servers()]
    assert sorted(final) == sorted(["a", "b", *added])  # nothing lost, nothing doubled
    assert bad_reads == []  # the poll never saw the list without a or b
