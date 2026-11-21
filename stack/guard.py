"""Laptop guard: watches the machine and the stack, so load tests never overload it.

- Exposes Prometheus metrics on 127.0.0.1:9101 (laptop CPU, available memory, load, each stack process' RSS).
- Writes ~/obs-stack/run/guard.json every 2 s: {"ok": bool, "why": "...", ...}. The load generator pauses while ok is false.
  Not ok when CPU > GUARD_CPU (70%) averaged over 10 s, or available memory < GUARD_MEM_GB (1.5 GB).

    uv run --no-project --with psutil --with prometheus-client python stack/guard.py
"""
from __future__ import annotations

import collections
import json
import os
import time
from pathlib import Path

import psutil
from prometheus_client import Gauge, start_http_server

H = Path(os.getenv("STACK_HOME", Path.home() / "obs-stack"))
RUN = H / "run"
CPU_MAX = float(os.getenv("GUARD_CPU", "70"))
MEM_MIN = float(os.getenv("GUARD_MEM_GB", "1.5")) * 2**30

cpu_g = Gauge("laptop_cpu_percent", "Laptop CPU use, %, 10 s average")
mem_g = Gauge("laptop_memory_available_bytes", "Laptop memory available")
load_g = Gauge("laptop_load1", "1-minute load average")
ok_g = Gauge("laptop_guard_ok", "1 when load tests may run, 0 when they're paused")
rss_g = Gauge("stack_process_rss_bytes", "Resident memory of each stack process (and its children)", ["part"])
cpu_p = Gauge("stack_process_cpu_percent", "CPU of each stack process (and its children), % of one core", ["part"])


def parts() -> dict[str, psutil.Process]:
    out = {}
    for f in RUN.glob("*.pid"):
        try:
            out[f.stem.removeprefix("app-")] = psutil.Process(int(f.read_text().strip()))
        except (ValueError, psutil.Error):
            pass
    return out


def tree(p: psutil.Process) -> list[psutil.Process]:
    try:
        return [p, *p.children(recursive=True)]
    except psutil.Error:
        return []


def main() -> None:
    start_http_server(9101, addr="127.0.0.1")
    window: collections.deque[float] = collections.deque(maxlen=5)
    psutil.cpu_percent(None)
    while True:
        time.sleep(2)
        window.append(psutil.cpu_percent(None))
        cpu = sum(window) / len(window)
        mem = psutil.virtual_memory().available
        cpu_g.set(cpu); mem_g.set(mem); load_g.set(os.getloadavg()[0])
        for name, p in parts().items():
            procs = tree(p)
            rss_g.labels(name).set(sum(q.memory_info().rss for q in procs if q.is_running()))
            cpu_p.labels(name).set(sum(q.cpu_percent(None) for q in procs if q.is_running()))
        why = []
        if cpu > CPU_MAX:
            why.append(f"cpu {cpu:.0f}% > {CPU_MAX:.0f}%")
        if mem < MEM_MIN:
            why.append(f"available memory {mem / 2**30:.1f} GB < {MEM_MIN / 2**30:.1f} GB")
        ok_g.set(0 if why else 1)
        tmp = RUN / "guard.json.tmp"
        tmp.write_text(json.dumps({"ok": not why, "why": "; ".join(why), "cpu": round(cpu, 1), "mem_gb": round(mem / 2**30, 2), "ts": time.time()}))
        tmp.replace(RUN / "guard.json")


if __name__ == "__main__":
    main()
