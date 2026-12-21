"""Traffic for the ledger API: reads of accounts and their transactions, arriving in small clumps (a page load asks
for an account and its transactions at once; several users at the same moment).

  workload.py production   long-running production traffic; appends to REQUEST_LOG (JSON lines)
  workload.py replay       prodproxy's load script: replays the timing of production's request log (REQUEST_LOG)
                           against REPLICA_ADDR for DURATION_S seconds, at RPS scale; prints one JSON line
Settings: LEDGER_ADDR [127.0.0.1:8071], TICKS [8] clumps a second, CONCURRENCY [8].
"""
from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ENV = os.environ.get


def path_for(i: int, tx: bool) -> str:
    return f"/accounts/{i}" + ("/transactions" if tx else "")


def get(addr: str, path: str) -> tuple[int, float, str]:
    t = time.time()
    err = ""
    try:
        st = urllib.request.urlopen(f"http://{addr}{path}", timeout=15).status
    except urllib.error.HTTPError as e:
        st = e.code
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            pass
    except Exception as e:
        st, err = 0, type(e).__name__
    return st, (time.time() - t) * 1000, err


def production() -> None:
    addr, log = ENV("LEDGER_ADDR", "127.0.0.1:8071"), open(ENV("REQUEST_LOG"), "a", buffering=1)
    ticks, conc = float(ENV("TICKS", "8")), int(ENV("CONCURRENCY", "8"))
    lock = threading.Lock()
    pool = ThreadPoolExecutor(conc)

    def one(tx: bool):
        i = random.randrange(1, 1001)
        t = time.time()
        st, ms, err = get(addr, path_for(i, tx))
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z",
                "method": "GET", "path": "/accounts/{id}/transactions" if tx else "/accounts/{id}", "status": st,
                "latency_ms": round(ms, 1)}
        if err:
            line["error"] = err
        with lock:
            log.write(json.dumps(line) + "\n")

    while True:
        for _ in range(random.choices([1, 2, 3, 6], [50, 25, 15, 10])[0]):
            pool.submit(one, random.random() < 0.5)
        time.sleep(random.expovariate(ticks))


def replay() -> None:
    addr = ENV("REPLICA_ADDR")
    duration, scale = float(ENV("DURATION_S", "60")), float(ENV("SCALE", "1") or 1)
    times = []
    for line in open(ENV("REQUEST_LOG")):
        try:
            d = json.loads(line)
            ts = d["ts"]
        except (ValueError, KeyError):
            continue
        times.append((time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + ts[19:-1]),
                      d.get("path", "").endswith("/transactions")))
    times.sort()
    if not times:
        sys.exit("REQUEST_LOG has no requests")
    start = times[0][0]
    plan = [(t - start, tx) for t, tx in times if t - start < duration]
    results, lock = [], threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "8")))

    def one(tx: bool):
        r = get(addr, path_for(random.randrange(1, 1001), tx))
        with lock:
            results.append(r)

    t0 = time.time()
    for off, tx in plan:
        for _ in range(max(1, round(scale)) if scale >= 1 else (1 if random.random() < scale else 0)):
            delay = t0 + off - time.time()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one, tx)
    pool.shutdown(wait=True)
    errors: dict[str, int] = {}
    for st, _, err in results:
        if st != 200:
            k = err or f"http_{st}"
            errors[k] = errors.get(k, 0) + 1
    print(json.dumps({"requests": len(results), "ok": sum(1 for st, _, _ in results if st == 200),
                      "latencies_ms": [round(ms, 1) for _, ms, _ in results], "errors": errors}))


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1]]()
