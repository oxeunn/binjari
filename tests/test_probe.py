from binjari.inventory import Server
from binjari.probe import parse_status

SERVER = Server("lab1", "192.0.2.10", "alice", 22)
OUTPUT = """##GPU
0, GPU-a, NVIDIA A100 80GB PCIe, 90, 30000, 81920, 70
1, GPU-b, NVIDIA A100 80GB PCIe, 0, 5, 81920, 30
##APPS
GPU-a, 11, 12000, alice                            /opt/conda/envs/x/bin/python train.py --gpus 0,1 --cfg /home/alice/a.yaml
GPU-a, 12, 12000, alice                            /opt/conda/envs/x/bin/python train.py --gpus 0,1 --cfg /home/alice/a.yaml
GPU-a, 13, 500, alice                            python -c from multiprocessing.spawn import spawn_main; spawn_main(tracker_fd=5)
GPU-a, 14, 6000, bob                              python -m vllm.entrypoints.api_server
GPU-a, 15, 40, bob                              python tiny.py
##SYS
1.5
32
100 50
1000 500
"""


def test_gpu_rows_and_free_flag():
    status = parse_status(SERVER, OUTPUT)
    busy, idle = status.gpus
    assert (busy.name, busy.util_pct, busy.free) == ("A100 80GB PCIe", 90, False)
    assert idle.free and idle.users == ()


def test_users_and_commands():
    busy = parse_status(SERVER, OUTPUT).gpus[0]
    alice, bob = busy.users
    assert (alice.user, alice.mem_mib, len(alice.processes)) == ("alice", 24500, 3)
    assert alice.processes[0].command == "python train.py --gpus 0,1 --cfg ~/a.yaml"
    assert alice.processes[-1].command == "(multiprocessing worker)"
    assert bob.user == "bob" and [p.command for p in bob.processes][0] == "python -m vllm.entrypoints.api_server"


def test_unknown_owner_and_tiny_users():
    output = OUTPUT.replace("GPU-a, 15, 40, bob", "GPU-a, 15, 900,").replace("python tiny.py", "")
    users = {u.user: u for u in parse_status(SERVER, output).gpus[0].users}
    assert "?" in users


def test_system_numbers():
    status = parse_status(SERVER, OUTPUT)
    assert (status.load1, status.cores, status.mem_total_mib, status.disk_free_kib) == (1.5, 32, 100, 500)


def test_nvidia_smi_message_becomes_the_card_error():
    output = OUTPUT.replace(OUTPUT.split("##APPS")[0], "##GPU\nNo devices were found\n")
    status = parse_status(SERVER, output)
    assert status.gpus == ()
    assert status.error == "nvidia-smi: No devices were found"


def test_bad_output_from_one_server_does_not_stop_the_poll(monkeypatch):
    from binjari import probe

    other = Server("lab2", "192.0.2.11", "alice", 22)
    prober = probe.Prober()
    def fake_parse(server, _out):
        if server.alias == "lab1":
            raise ValueError("boom")
        return probe.error_status(server, "ok")

    class Client:
        def exec_command(self, *a, **k):
            class Out:
                def read(self):
                    return b""
            return None, Out(), None

    monkeypatch.setattr(prober, "_client", lambda *a: Client())
    monkeypatch.setattr(probe, "parse_status", fake_parse)
    statuses = {s.alias: s for s in prober.poll([SERVER, other], {})}
    assert statuses["lab1"].error.startswith("Could not read status: ValueError")
    assert statuses["lab2"].error == "ok"
