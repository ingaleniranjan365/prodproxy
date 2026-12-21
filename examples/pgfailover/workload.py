"""Traffic for the orders API: customers placing orders (half the requests) and looking them up.

  workload.py production   long-running production traffic; appends to REQUEST_LOG (JSON lines)
  workload.py replay       prodproxy's load script: replays the timing of production's request log (REQUEST_LOG)
                           against REPLICA_ADDR for DURATION_S seconds, at RPS scale; prints one JSON line.
                           With DB_EVENTS (production's managed-PostgreSQL event log) and MANAGED_CONTROL (the replica's
                           managed-PostgreSQL control port), it also replays production's maintenance: the failover
                           and how long the cluster endpoint took to follow it, LEAD_S [15] seconds into the replay.
Settings: ORDERS_ADDR [127.0.0.1:8075], RPS [20], CONCURRENCY [8].
"""
from __future__ import annotations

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
IDS: list[str] = []


def call(addr: str, add: bool) -> tuple[int, float, str, str]:
    if add or not IDS:
        path, tmpl, data = "/orders", "/orders", json.dumps({"customer": f"c{random.randrange(1, 5001)}",
                                                             "amount_cents": random.randrange(100, 50000)}).encode()
    else:
        path, tmpl, data = f"/orders/{random.choice(IDS[-2000:])}", "/orders/{id}", None
    t = time.time()
    err = ""
    try:
        req = urllib.request.Request(f"http://{addr}{path}", method="POST" if data else "GET", data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            st = r.status
            if data:
                try:
                    IDS.append(json.loads(r.read())["id"])
                except Exception:
                    pass
    except urllib.error.HTTPError as e:
        st = e.code
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            pass
    except Exception as e:
        st, err = 0, type(e).__name__
    return st, (time.time() - t) * 1000, err, tmpl


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def parse(ts: str) -> float:
    import calendar
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + ts[19:-1])


def production() -> None:
    addr, log = ENV("ORDERS_ADDR", "127.0.0.1:8075"), open(ENV("REQUEST_LOG"), "a", buffering=1)
    rps, lock = float(ENV("RPS", "20")), threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "8")))

    def one(add: bool):
        t = time.time()
        st, ms, err, tmpl = call(addr, add)
        line = {"ts": stamp(t), "method": "POST" if add else "GET", "path": tmpl, "status": st, "latency_ms": round(ms, 1)}
        if err:
            line["error"] = err
        with lock:
            log.write(json.dumps(line) + "\n")

    while True:
        pool.submit(one, random.random() < 0.5)
        time.sleep(random.expovariate(rps))


def incident(events_file: str) -> dict | None:
    ev = []
    for line in open(events_file):
        try:
            d = json.loads(line)
            ev.append((parse(d["ts"]), d.get("message", "")))
        except (ValueError, KeyError):
            continue
    start = next((t for t, m in ev if m.startswith("Started failover of DB cluster")), None)
    moved = next((t for t, m in ev if start and t >= start and m.startswith("Cluster endpoint now resolves")), None)
    if not (start and moved):
        return None
    return {"at": start, "lag_s": round(moved - start, 1)}


def replay() -> None:
    addr = ENV("REPLICA_ADDR")
    duration, scale = float(ENV("DURATION_S", "60")), float(ENV("SCALE", "1") or 1)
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
    inc = incident(ENV("DB_EVENTS")) if ENV("DB_EVENTS") and ENV("MANAGED_CONTROL") else None
    lead = float(ENV("LEAD_S", "15"))
    # replay the part of production around its incident, so the failover lands LEAD_S into the replay
    start = (inc["at"] - lead) if inc else times[0][0]
    if inc and duration < lead + inc["lag_s"] + 30:
        print(json.dumps({"note": f"DURATION_S {duration:g} is shorter than production's failover window "
                          f"({inc['lag_s']:g} s plus {lead:g} s lead and 30 s after); replaying all of it"}), file=sys.stderr)
        duration = lead + inc["lag_s"] + 30
    plan = [(t - start, add) for t, add in times if 0 <= t - start < duration]
    if len(plan) < 10:  # production's log does not cover the window: use its rate
        rate = len(times) / max(1.0, times[-1][0] - times[0][0])
        plan, off = [], 0.0
        while off < duration:
            plan.append((off, random.random() < 0.5))
            off += random.expovariate(rate)
    results, lock = [], threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "8")))
    t0 = time.time()

    def one(add: bool):
        r = call(addr, add)
        with lock:
            results.append((time.time() - t0, add, *r[:3]))

    if inc:
        def trigger():
            time.sleep(lead)
            host, port = ENV("MANAGED_CONTROL").rsplit(":", 1)
            with socket.create_connection((host, int(port)), 5) as s:
                s.sendall(f"failover {inc['lag_s']}\n".encode())
                s.recv(100)
        threading.Thread(target=trigger, daemon=True).start()
    for off, add in plan:
        for _ in range(max(1, round(scale)) if scale >= 1 else (1 if random.random() < scale else 0)):
            delay = t0 + off - time.time()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one, add)
    pool.shutdown(wait=True)
    errors: dict[str, int] = {}
    for _, _, st, _, err in results:
        if st != 200:
            k = err or f"http_{st}"
            errors[k] = errors.get(k, 0) + 1
    out = {"requests": len(results), "ok": sum(1 for r in results if r[2] == 200),
           "latencies_ms": [round(r[3], 1) for r in results], "errors": errors}
    if inc:
        failed_writes = [r[0] for r in results if r[1] and r[2] != 200]
        out["maintenance"] = {"failover_at_s": lead, "endpoint_lag_s": inc["lag_s"],
                              "writes": sum(1 for r in results if r[1]), "failed_writes": len(failed_writes),
                              "failed_writes_from_s": round(min(failed_writes), 1) if failed_writes else None,
                              "failed_writes_until_s": round(max(failed_writes), 1) if failed_writes else None,
                              "slowest_write_ms": round(max((r[3] for r in results if r[1]), default=0))}
    print(json.dumps(out))


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1]]()
