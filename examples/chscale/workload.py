"""Traffic for the events API: dashboards reading a site's page views (60%) and page views being recorded (40%).

  workload.py production   long-running production traffic; appends to REQUEST_LOG (JSON lines)
  workload.py replay       prodproxy's load script: replays the timing of production's request log (REQUEST_LOG)
                           against REPLICA_ADDR for DURATION_S seconds. With CH_EVENTS (production's managed-ClickHouse
                           event log) and SCALE_CONTROL (the replica's proxy stand-in's control port), it also replays
                           production's scaling events, the first LEAD_S [15] seconds into the replay and the rest at
                           production's spacing.
Settings: EVENTS_ADDR [127.0.0.1:8074], RPS [20], CONCURRENCY [8].
"""
from __future__ import annotations

import calendar
import json
import os
import random
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ENV = os.environ.get


def call(addr: str, post: bool) -> tuple[int, float, str, str]:
    site = random.randrange(1, 201)
    t = time.time()
    err = ""
    try:
        req = urllib.request.Request(f"http://{addr}/sites/{site}/views", method="POST" if post else "GET",
                                     data=b"" if post else None)
        st = urllib.request.urlopen(req, timeout=15).status
    except urllib.error.HTTPError as e:
        st = e.code
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            pass
    except Exception as e:
        st, err = 0, type(e).__name__
    return st, (time.time() - t) * 1000, err, "POST" if post else "GET"


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def parse(ts: str) -> float:
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + ts[19:-1])


def production() -> None:
    addr, log = ENV("EVENTS_ADDR", "127.0.0.1:8074"), open(ENV("REQUEST_LOG"), "a", buffering=1)
    rps, lock = float(ENV("RPS", "20")), threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "8")))

    def one(post: bool):
        t = time.time()
        st, ms, err, m = call(addr, post)
        line = {"ts": stamp(t), "method": m, "path": "/sites/{id}/views", "status": st, "latency_ms": round(ms, 1)}
        if err:
            line["error"] = err[:200]
        with lock:
            log.write(json.dumps(line) + "\n")

    while True:
        pool.submit(one, random.random() < 0.4)
        time.sleep(random.expovariate(rps))


def scale_times(path: str) -> list[float]:
    out = []
    for line in open(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if str(d.get("message", "")).startswith("Scaling"):
            out.append(parse(d["ts"]))
    return out


def replay() -> None:
    addr = ENV("REPLICA_ADDR")
    duration = float(ENV("DURATION_S", "60"))
    times = []
    for line in open(ENV("REQUEST_LOG")):
        try:
            d = json.loads(line)
            times.append((parse(d["ts"]), d.get("method") == "POST"))
        except (ValueError, KeyError):
            continue
    times.sort()
    if not times:
        sys.exit("REQUEST_LOG has no requests")
    scales = scale_times(ENV("CH_EVENTS")) if ENV("CH_EVENTS") and ENV("SCALE_CONTROL") else []
    lead = float(ENV("LEAD_S", "15"))
    start = (scales[0] - lead) if scales else times[0][0]
    plan_scales = [s - start for s in scales if 0 <= s - start < duration]
    plan = [(t - start, post) for t, post in times if 0 <= t - start < duration]
    results, lock = [], threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "8")) * 2)
    t0 = time.time()

    def one(post: bool):
        r = call(addr, post)
        with lock:
            results.append((time.time() - t0, *r))

    def scaler():
        host, port = ENV("SCALE_CONTROL").rsplit(":", 1)
        for off in plan_scales:
            delay = t0 + off - time.time()
            if delay > 0:
                time.sleep(delay)
            with socket.create_connection((host, int(port)), 5) as s:
                s.sendall(b"scale\n")
                s.recv(100)

    if plan_scales:
        threading.Thread(target=scaler, daemon=True).start()
    for off, post in plan:
        delay = t0 + off - time.time()
        if delay > 0:
            time.sleep(delay)
        pool.submit(one, post)
    pool.shutdown(wait=True)
    errors: dict[str, int] = {}
    for _, st, _, err, _ in results:
        if st != 200:
            k = (err or f"http_{st}")[:120]
            errors[k] = errors.get(k, 0) + 1
    out = {"requests": len(results), "ok": sum(1 for r in results if r[1] == 200),
           "latencies_ms": [round(r[2], 1) for r in results], "errors": errors}
    if plan_scales:
        out["scaling"] = {"events_at_s": [round(s, 1) for s in plan_scales],
                          "failed": sum(1 for r in results if r[1] != 200),
                          "slower_than_3s": sum(1 for r in results if r[2] > 3000),
                          "slowest_ms": round(max((r[2] for r in results), default=0))}
    print(json.dumps(out))


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1]]()
