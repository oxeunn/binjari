"""Serve the dashboard with made-up servers, for screenshots and UI work. No SSH, no keychain.

    uv run scripts/demo.py            # prints the URL; Ctrl+C to stop
    uv run scripts/demo.py --update   # also show the "new version available" notice
"""

import math
import os
import secrets
import sys
import tempfile
import threading
from dataclasses import asdict
from datetime import datetime
from http.server import ThreadingHTTPServer

os.environ["BINJARI_HOME"] = tempfile.mkdtemp(prefix="binjari-demo-")  # never touch the real server list

from binjari import inventory  # noqa: E402
from binjari.app import HOST, POLL_INTERVAL_S, make_handler  # noqa: E402
from binjari.probe import Gpu, GpuProcess, GpuUser, Status  # noqa: E402

GIB = 1024


def history(base: int, wobble: int, phase: float) -> tuple[int, ...]:
    return tuple(max(0, min(100, round(base + wobble * math.sin(i / 6 + phase)))) for i in range(60))


def gpu(index, name, total_gib, temp, procs=(), util=0, phase=0.0):
    users: dict[str, list[GpuProcess]] = {}
    for pid, (user, gib, command) in enumerate(procs, start=4100 + index * 10):
        users.setdefault(user, []).append(GpuProcess(pid, round(gib * GIB), command))
    gpu_users = tuple(sorted((GpuUser(u, sum(p.mem_mib for p in ps), tuple(ps)) for u, ps in users.items()),
                             key=lambda g: -g.mem_mib))
    used = sum(u.mem_mib for u in gpu_users)
    return Gpu(index, name, util, used, total_gib * GIB, temp, gpu_users, free=not procs,
               util_history=history(util, 6 if procs else 0, phase) if procs else (0,) * 60)


def server(alias, host, user, gpus, load, cores, mem_used_gib, mem_total_gib, disk_free_tib, disk_total_tib, error=None):
    return Status(alias, host, user, 22, datetime.now().isoformat(timespec="seconds"), error, tuple(gpus),
                  load, cores, mem_total_gib * GIB, (mem_total_gib - mem_used_gib) * GIB,
                  round(disk_total_tib * 1024**3), round(disk_free_tib * 1024**3))


TRAIN = "python -u -m train --config ~/projects/vla/configs/h64_seed{}.yaml"
WORKER = "(multiprocessing worker)"

SERVERS = [
    server("lab-a100", "192.0.2.10", "alice", [
        gpu(0, "A100 80GB PCIe", 80, 66, [("alice", 66, TRAIN.format(42))] + [("alice", 0.5, WORKER)] * 8, 98, 0.0),
        gpu(1, "A100 80GB PCIe", 80, 61, [("bob", 38, "python finetune.py --model llama-8b --lora-r 16")], 87, 1.2),
        gpu(2, "A100 80GB PCIe", 80, 29),
        gpu(3, "A100 80GB PCIe", 80, 47, [("carol", 11, "python ~/diffusion/sample.py --steps 50 --batch 32")], 41, 2.0),
    ], 18, 64, 412, 1007, 0.9, 3.4),
    server("lab-h200", "192.0.2.11", "alice", [
        gpu(0, "H200", 140, 58, [("dave", 92, "torchrun --nproc 2 pretrain.py --data /data/web-1b")], 96, 0.4),
        gpu(1, "H200", 140, 57, [("dave", 92, "torchrun --nproc 2 pretrain.py --data /data/web-1b")], 95, 0.5),
        gpu(2, "H200", 140, 31),
        gpu(3, "H200", 140, 33),
    ], 43, 96, 640, 2015, 12.5, 15.0),
    server("lab-l40s", "192.0.2.12", "alice", [
        gpu(0, "L40S", 48, 52, [("erin", 30, "VLLM::EngineCore"), ("erin", 0.8, "uvicorn api.server:app --port 8800"),
                                ("frank", 4, "python eval.py --task a"), ("frank", 4, "python eval.py --task b"),
                                ("frank", 4, "python eval.py --task c")], 23, 3.0),
        gpu(1, "L40S", 48, 27),
    ], 4, 32, 96, 256, 1.6, 3.6),
    server("lab-a6000", "192.0.2.13", "alice", [
        gpu(0, "RTX A6000", 48, 64, [("grace", 22, "python train_seg.py --epochs 80")], 91, 0.7),
        gpu(1, "RTX A6000", 48, 35),
    ], 6, 32, 80, 256, 0.4, 1.8),
    server("lab-rtx", "192.0.2.15", "alice", [
        gpu(i, "RTX 4090", 24, 40 + 3 * i, [("heidi", 18, f"python sweep.py --lr 3e-4 --seed {i}")] if i < 4 else [], 70 + 5 * i if i < 4 else 0, i * 0.5)
        for i in range(6)
    ], 22, 48, 150, 512, 0.7, 1.8),
    server("lab-v100", "192.0.2.14", "alice", [
        gpu(i, "V100 32GB", 32, 33 + i) for i in range(4)
    ], 1, 40, 40, 384, 2.2, 3.6),
]


class DemoMonitor:
    """Serves SERVERS in the order of a throwaway ssh_config, so dragging cards works."""

    def __init__(self) -> None:
        inventory.ensure_config()
        for s in SERVERS:
            inventory.ssh_config_path().open("a").write(f"\nHost {s.alias}\n    HostName {s.hostname}\n")

    def snapshot(self) -> dict:
        by_alias = {s.alias: s for s in SERVERS}
        ordered = [by_alias[s.alias] for s in inventory.load_servers() if s.alias in by_alias]
        return {"updated": datetime.now().isoformat(timespec="seconds"), "interval_s": POLL_INTERVAL_S,
                "error": None, "servers": [asdict(s) for s in ordered],
                "update": {"version": "9.9.9", "url": "https://github.com/oxeunn/binjari/releases"} if "--update" in sys.argv else None}

    def refresh_soon(self) -> None: ...
    def retry_now(self, alias: str) -> None: ...
    def drop(self, alias: str) -> None: ...


if __name__ == "__main__":
    httpd = ThreadingHTTPServer((HOST, 0), make_handler(DemoMonitor(), secrets.token_urlsafe(24)))
    print(f"http://{HOST}:{httpd.server_address[1]}/", flush=True)
    try:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
