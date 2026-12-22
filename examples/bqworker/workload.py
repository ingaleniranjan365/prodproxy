"""Traffic for the sign-ups API: new users signing up (POST /signups), which queues a welcome email each.

  workload.py production   long-running production traffic; appends to REQUEST_LOG (JSON lines)
  workload.py replay       prodproxy's load script: replays the timing of production's request log (REQUEST_LOG)
                           against REPLICA_ADDR for DURATION_S seconds, at RPS scale; prints one JSON line.
                           With REDIS_EVENTS (production's managed-Redis event log) and MANAGED_CONTROL (the replica's
                           managed-Redis control port), it also replays production's maintenance: the same number of
                           failovers, as far apart, each with the endpoint unavailable as long, LEAD_S [15] seconds in.
                           With MAIL_LOG (the replica's mail provider log) it reports how many accepted sign-ups got
                           their welcome email, and how many got it more than once.
Settings: SIGNUP_ADDR [127.0.0.1:8075], RPS [8], CONCURRENCY [16].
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


def signup(addr: str, email: str) -> tuple[int, float, str]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://{addr}/signups", method="POST", data=json.dumps({"email": email}).encode(),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, (time.time() - t) * 1000, ""
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            err = ""
        return e.code, (time.time() - t) * 1000, err
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def parse(ts: str) -> float:
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + ts[19:-1])


def email(prefix: str) -> str:
    return f"{prefix}{random.randrange(10**9):09d}@example.com"


def production() -> None:
    addr, log = ENV("SIGNUP_ADDR", "127.0.0.1:8075"), open(ENV("REQUEST_LOG"), "a", buffering=1)
    rps, lock = float(ENV("RPS", "8")), threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "16")))

    def one():
        t = time.time()
        st, ms, err = signup(addr, email("user"))
        line = {"ts": stamp(t), "method": "POST", "path": "/signups", "status": st, "latency_ms": round(ms, 1)}
        if err:
            line["error"] = err
        with lock:
            log.write(json.dumps(line) + "\n")

    while True:
        pool.submit(one)
        time.sleep(random.expovariate(rps))


def maintenance(events_file: str) -> dict | None:
    ev = []
    for line in open(events_file):
        try:
            d = json.loads(line)
            ev.append((parse(d["ts"]), d.get("message", ""), d))
        except (ValueError, KeyError):
            continue
    start = next((t for t, m, _ in ev if m.startswith("Maintenance started")), None)
    if start is None:
        return None
    steps = [(t, d) for t, m, d in ev if t >= start and m.startswith("Failover") and "moving" in m]
    done = [d for t, m, d in ev if t >= start and m.startswith("Failover") and m.endswith("accepting connections")]
    if not steps:
        return None
    switch = done[0].get("endpoint_unavailable_s", 2) if done else 2
    # the stand-in waits EVERY seconds after a failover completes, so failovers start EVERY + SWITCH apart
    every = round((steps[-1][0] - steps[0][0]) / (len(steps) - 1) - switch, 1) if len(steps) > 1 else 10.0
    return {"at": steps[0][0], "failovers": len(steps), "every_s": every, "switch_s": switch}


def replay() -> None:
    addr = ENV("REPLICA_ADDR")
    duration, scale = float(ENV("DURATION_S", "60")), float(ENV("SCALE", "1") or 1)
    times = []
    for line in open(ENV("REQUEST_LOG")):
        try:
            times.append(parse(json.loads(line)["ts"]))
        except (ValueError, KeyError):
            continue
    times.sort()
    if not times:
        sys.exit("REQUEST_LOG has no requests")
    inc = maintenance(ENV("REDIS_EVENTS")) if ENV("REDIS_EVENTS") and ENV("MANAGED_CONTROL") else None
    lead = float(ENV("LEAD_S", "15"))
    start = (inc["at"] - lead) if inc else times[0]
    if inc:
        need = lead + inc["every_s"] * (inc["failovers"] - 1) + inc["switch_s"] + 30
        if duration < need:
            print(json.dumps({"note": f"DURATION_S {duration:g} is shorter than production's maintenance plus 30 s; "
                              f"replaying {need:g} s"}), file=sys.stderr)
            duration = need
    plan = [t - start for t in times if 0 <= t - start < duration]
    if len(plan) < 10:  # production's log does not cover the window: use its rate
        rate = len(times) / max(1.0, times[-1] - times[0])
        plan, off = [], 0.0
        while off < duration:
            plan.append(off)
            off += random.expovariate(rate)
    run = f"r{int(time.time())}-"
    results, lock = [], threading.Lock()
    # open loop, like the judge: a request is sent when it is due, even while earlier ones hang
    pool = ThreadPoolExecutor(max(200, int(ENV("CONCURRENCY", "16"))))
    t0 = time.time()
    health: list[tuple[float, float | None]] = []

    def one():
        e = email(run)
        r = signup(addr, e)
        with lock:
            results.append((time.time() - t0, e, *r))

    def probe():
        while time.time() - t0 < duration + 5:
            t = time.time()
            try:
                urllib.request.urlopen(f"http://{addr}/health", timeout=1).read()
                health.append((t - t0, (time.time() - t) * 1000))
            except Exception:
                health.append((t - t0, None))
            time.sleep(max(0.0, 0.5 - (time.time() - t)))

    threading.Thread(target=probe, daemon=True).start()
    if inc:
        def trigger():
            time.sleep(lead)
            host, port = ENV("MANAGED_CONTROL").rsplit(":", 1)
            with socket.create_connection((host, int(port)), 5) as s:
                s.sendall(f"maintenance {inc['failovers']} {inc['every_s']} {inc['switch_s']}\n".encode())
                s.recv(100)
        threading.Thread(target=trigger, daemon=True).start()
    for off in plan:
        for _ in range(max(1, round(scale)) if scale >= 1 else (1 if random.random() < scale else 0)):
            delay = t0 + off - time.time()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one)
    pool.shutdown(wait=True)
    time.sleep(float(ENV("SETTLE_S", "20")))
    errors: dict[str, int] = {}
    for r in results:
        if r[2] != 202:
            k = r[4] or f"http_{r[2]}"
            errors[k] = errors.get(k, 0) + 1
    out = {"requests": len(results), "ok": sum(1 for r in results if r[2] == 202),
           "latencies_ms": [round(r[3], 1) for r in results], "errors": errors,
           "health": {"probes": len(health), "failed": sum(1 for _, ms in health if ms is None),
                      "longest_unanswered_s": longest_gap(health)}}
    if ENV("MAIL_LOG"):
        sent: dict[str, int] = {}
        for line in open(ENV("MAIL_LOG")):
            try:
                to = json.loads(line)["to"]
            except (ValueError, KeyError):
                continue
            if to.startswith(run):
                sent[to] = sent.get(to, 0) + 1
        accepted = [r[1] for r in results if r[2] == 202]
        out["emails"] = {"accepted_signups": len(accepted), "emailed": sum(1 for e in accepted if e in sent),
                         "missing": sum(1 for e in accepted if e not in sent),
                         "sent_more_than_once": sum(1 for v in sent.values() if v > 1)}
    if inc:
        out["maintenance"] = {"at_s": lead, **{k: inc[k] for k in ("failovers", "every_s", "switch_s")}}
    print(json.dumps(out))


def longest_gap(health: list[tuple[float, float | None]]) -> float:
    longest, since = 0.0, None
    for t, ms in health:
        if ms is None:
            since = t if since is None else since
            longest = max(longest, t - since + 1)
        else:
            since = None
    return round(longest, 1)


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1]]()
