"""Traffic for the points API, the way the mobile app sends it: credits after purchases (most requests) and balance
reads. A credit carries an X-Request-Id; when it fails (a 5xx, or no answer within 5 s) the app tries again a second
later with the same id, up to 3 attempts in all.

  workload.py production   long-running production traffic; appends one JSON line per HTTP attempt to REQUEST_LOG
  workload.py replay       prodproxy's load script: replays the timing of production's request log (REQUEST_LOG)
                           against REPLICA_ADDR for DURATION_S seconds, with the app's retries. With REDIS_EVENTS
                           (production's managed-Redis event log) and MANAGED_CONTROL (the replica's managed-Redis
                           control port), it also replays production's maintenance restart, LEAD_S [15] seconds in.
                           At the end it reads back every balance it touched and compares it with the credits the app
                           saw succeed. Prints one JSON line.
Settings: POINTS_ADDR [127.0.0.1:8075], RPS [20], CONCURRENCY [16].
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
import uuid
from concurrent.futures import ThreadPoolExecutor

ENV = os.environ.get
ATTEMPTS, RETRY_AFTER_S, CLIENT_TIMEOUT_S = 3, 1.0, 5.0


def http(addr: str, method: str, path: str, rid: str) -> tuple[int, float, str, dict]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://{addr}{path}", method=method, data=b"" if method == "POST" else None,
                                     headers={"X-Request-Id": rid})
        with urllib.request.urlopen(req, timeout=CLIENT_TIMEOUT_S) as r:
            return r.status, (time.time() - t) * 1000, "", json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            err = ""
        return e.code, (time.time() - t) * 1000, err, {}
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__, {}


def credit(addr: str, member: str, points: int, record) -> bool:
    """One purchase's credit, with the app's retries. Returns whether the app saw it succeed."""
    rid = str(uuid.uuid4())
    for attempt in range(1, ATTEMPTS + 1):
        t = time.time()
        st, ms, err, _ = http(addr, "POST", f"/members/{member}/points?earn={points}", rid)
        record(t, "POST", st, ms, err, rid, attempt)
        if st == 200:
            return True
        if 400 <= st < 500:
            return False
        if attempt < ATTEMPTS:
            time.sleep(RETRY_AFTER_S)
    return False


def balance(addr: str, member: str) -> int | None:
    st, _, _, body = http(addr, "GET", f"/members/{member}/points", str(uuid.uuid4()))
    return body.get("balance") if st == 200 else None


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def parse(ts: str) -> float:
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + ts[19:-1])


def production() -> None:
    addr, log = ENV("POINTS_ADDR", "127.0.0.1:8075"), open(ENV("REQUEST_LOG"), "a", buffering=1)
    rps, lock = float(ENV("RPS", "20")), threading.Lock()
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "16")))

    def record(t, method, st, ms, err, rid, attempt):
        line = {"ts": stamp(t), "method": method, "path": "/members/{id}/points", "status": st,
                "latency_ms": round(ms, 1), "request_id": rid}
        if method == "POST":
            line["attempt"] = attempt
        if err:
            line["error"] = err
        with lock:
            log.write(json.dumps(line) + "\n")

    def one(post: bool):
        member = f"m{random.randrange(1, 3001)}"
        if post:
            credit(addr, member, random.randint(1, 50), record)
        else:
            t = time.time()
            rid = str(uuid.uuid4())
            st, ms, err, _ = http(addr, "GET", f"/members/{member}/points", rid)
            record(t, "GET", st, ms, err, rid, 1)

    while True:
        pool.submit(one, random.random() < 0.8)
        time.sleep(random.expovariate(rps))


def incident(events_file: str) -> dict | None:
    ev = []
    for line in open(events_file):
        try:
            d = json.loads(line)
            ev.append((parse(d["ts"]), d.get("message", "")))
        except (ValueError, KeyError):
            continue
    down = next((t for t, m in ev if "is restarting" in m), None)
    up = next((t for t, m in ev if down and t >= down and "is available again" in m), None)
    return {"at": down, "down_s": round(up - down, 1)} if down and up else None


def replay() -> None:
    addr = ENV("REPLICA_ADDR")
    duration = float(ENV("DURATION_S", "60"))
    times = []
    for line in open(ENV("REQUEST_LOG")):
        try:
            d = json.loads(line)
            if d.get("method") == "GET" or d.get("attempt", 1) == 1:  # first attempts only: retries are the app's doing
                times.append((parse(d["ts"]), d.get("method") == "POST"))
        except (ValueError, KeyError):
            continue
    times.sort()
    if not times:
        sys.exit("REQUEST_LOG has no requests")
    inc = incident(ENV("REDIS_EVENTS")) if ENV("REDIS_EVENTS") and ENV("MANAGED_CONTROL") else None
    lead = float(ENV("LEAD_S", "15"))
    start = (inc["at"] - lead) if inc else times[0][0]
    if inc and duration < lead + inc["down_s"] + 20:
        duration = lead + inc["down_s"] + 20
    plan = [(t - start, post) for t, post in times if 0 <= t - start < duration]
    if len(plan) < 10:  # production's log does not cover the window: use its rate
        rate = len(times) / max(1.0, times[-1][0] - times[0][0])
        plan, off = [], 0.0
        while off < duration:
            plan.append((off, random.random() < 0.8))
            off += random.expovariate(rate)
    tag = f"r{random.randrange(10**6)}"  # members of this replay only, so balances start at 0
    attempts, lock = [], threading.Lock()
    expected: dict[str, int] = {}
    pool = ThreadPoolExecutor(int(ENV("CONCURRENCY", "16")) * 4)
    t0 = time.time()

    def record(t, method, st, ms, err, rid, attempt):
        with lock:
            attempts.append((t - t0, method, st, ms, err, attempt))

    def one(post: bool):
        member = f"{tag}m{random.randrange(1, 301)}"
        if post:
            pts = random.randint(1, 50)
            if credit(addr, member, pts, record):
                with lock:
                    expected[member] = expected.get(member, 0) + pts
            else:
                with lock:
                    expected.setdefault(member, 0)
        else:
            t = time.time()
            st, ms, err, _ = http(addr, "GET", f"/members/{member}/points", "replay")
            record(t, "GET", st, ms, err, 1)

    if inc:
        def trigger():
            time.sleep(lead)
            host, port = ENV("MANAGED_CONTROL").rsplit(":", 1)
            with socket.create_connection((host, int(port)), 30) as s:
                s.sendall(f"maintenance {inc['down_s']}\n".encode())
                s.recv(100)
        threading.Thread(target=trigger, daemon=True).start()
    for off, post in plan:
        delay = t0 + off - time.time()
        if delay > 0:
            time.sleep(delay)
        pool.submit(one, post)
    pool.shutdown(wait=True)
    time.sleep(2)
    over = under = over_points = 0
    unreadable = 0
    for member, exp in expected.items():
        got = balance(addr, member)
        if got is None:
            unreadable += 1
        elif got > exp:
            over += 1
            over_points += got - exp
        elif got < exp:
            under += 1
    errors: dict[str, int] = {}
    for _, _, st, _, err, _ in attempts:
        if st != 200:
            k = err or f"http_{st}"
            errors[k] = errors.get(k, 0) + 1
    out = {"requests": len(attempts), "ok": sum(1 for a in attempts if a[2] == 200),
           "latencies_ms": [round(a[3], 1) for a in attempts], "errors": errors,
           "retries": sum(1 for a in attempts if a[5] > 1),
           "balances": {"members_checked": len(expected), "higher_than_credited": over, "extra_points": over_points,
                        "lower_than_credited": under, "unreadable": unreadable}}
    if inc:
        out["maintenance"] = {"restart_at_s": lead, "down_s": inc["down_s"]}
    print(json.dumps(out))


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1]]()
