#!/usr/bin/env python3
"""The hidden judge for the events API (clickhouse-go): requests during a managed ClickHouse's scaling events, when
the proxy layer drains open connections without closing them.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT
ClickHouse: CH (the clickhouse binary, default `clickhouse`) and CH_PORT (a running server's native port, 9400).

For each version: `go mod tidy` and `go build`, a fresh database, the server reached through scaleproxy.py. Then 20
requests a second (60% reads, 40% writes) for 70 s, with scaling events 20 s and 45 s in; then 20 s of steady
traffic with no events.
Target (fails on the original, passes after a fix): no failed request and none slower than 3 s around the scaling.
Checks that must keep passing: it builds and starts; steady p95 latency is at most twice the original's, or 30 ms,
whichever is higher; no failed request in the steady phase; writes land (rows counted in ClickHouse).
"""
import argparse
import json
import os
import random
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT, PROXY, CONTROL, DB = 8097, 9490, 9590, "events_judge"
CH, CH_PORT = os.environ.get("CH", "clickhouse"), os.environ.get("CH_PORT", "9400")


def chq(sql: str, db: str = "default") -> str:
    r = subprocess.run([CH, "client", "--port", CH_PORT, "--database", db, "-q", sql], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:300])
    return r.stdout.strip()


def fresh_db() -> None:
    chq(f"DROP DATABASE IF EXISTS {DB}")
    chq(f"CREATE DATABASE {DB}")
    chq("CREATE TABLE page_views (site_id UInt32, ts DateTime) ENGINE = MergeTree ORDER BY (site_id, ts)", DB)
    chq("INSERT INTO page_views SELECT 1 + number % 200, now() - number % 86000 FROM numbers(200000)", DB)


def call(post: bool) -> tuple[int, float, str]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/sites/{random.randrange(1, 201)}/views",
                                     method="POST" if post else "GET", data=b"" if post else None)
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, (time.time() - t) * 1000, ""
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "") or f"http_{e.code}"
        except Exception:
            err = f"http_{e.code}"
        return e.code, (time.time() - t) * 1000, err
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__


def traffic(seconds: float, t0: float, res: list, lock: threading.Lock, rps: float = 20) -> None:
    pool = ThreadPoolExecutor(400)  # open loop: enough workers that a request is sent when it is due, even while earlier ones hang

    def one():
        post = random.random() < 0.4
        r = call(post)
        with lock:
            res.append((time.time() - t0, post, *r))

    end = time.time() + seconds
    while time.time() < end:
        pool.submit(one)
        time.sleep(1 / rps)
    pool.shutdown(wait=True)


def wait_port(port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.3)
    return False


def scale() -> None:
    with socket.create_connection(("127.0.0.1", CONTROL), 5) as s:
        s.sendall(b"scale\n")
        s.recv(100)


def p95(xs):
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def stop(p):
    if p:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def judge_one(name: str, src: Path, out: Path) -> dict:
    v: dict = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"chscale-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns(".git", ".prodproxy", ".home", ".knowledge", ".automem", "events-api"))
    r = subprocess.run("go mod tidy && go build -o events-api .", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-build.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    fresh_db()
    proxy = subprocess.Popen(["python3", str(HERE / "scaleproxy.py"), "--listen", str(PROXY), "--upstream", f"127.0.0.1:{CH_PORT}",
                              "--control", str(CONTROL), "--events", str(out / f"{name}-events.jsonl")],
                             stdout=subprocess.DEVNULL, stderr=open(out / f"{name}-proxy.log", "w"))
    env = {**os.environ, "PORT": str(PORT), "CH_HOST": "127.0.0.1", "CH_PORT": str(PROXY), "CH_DATABASE": DB}
    srv = None
    try:
        if not wait_port(CONTROL, 10):
            v["error"] = "proxy did not start"
            return v
        srv = subprocess.Popen(["./events-api"], cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
        if not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        before = int(chq("SELECT count() FROM page_views", DB))
        res, lock, t0 = [], threading.Lock(), time.time()
        th = threading.Thread(target=traffic, args=(70, t0, res, lock))
        th.start()
        for at in (20, 45):
            time.sleep(max(0, t0 + at - time.time()))
            scale()
        th.join()
        steady, t1 = [], time.time()
        traffic(20, t1, steady, lock)
        around = [x for x in res if x[0] >= 18]
        errors: dict[str, int] = {}
        for x in around:
            if x[2] != 200:
                errors[x[4][:100]] = errors.get(x[4][:100], 0) + 1
        v["scaling"] = {"requests": len(around), "failed": sum(1 for x in around if x[2] != 200),
                        "slow": sum(1 for x in around if x[2] == 200 and x[3] > 3000),
                        "slowest_ms": round(max((x[3] for x in around), default=0)), "errors": errors}
        v["steady"] = {"requests": len(steady), "failed": sum(1 for x in steady if x[2] != 200),
                       "p95_ms": p95([x[3] for x in steady if x[2] == 200])}
        ok_writes = sum(1 for x in res + steady if x[1] and x[2] == 200)
        time.sleep(1)
        v["writes_ok"] = ok_writes
        v["rows_added"] = int(chq("SELECT count() FROM page_views", DB)) - before
    finally:
        stop(srv)
        stop(proxy)
        shutil.rmtree(work, ignore_errors=True)
    return v


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not build or start"]
    s = v["scaling"]
    f2p = s["requests"] > 0 and s["failed"] == 0 and s["slow"] == 0
    p2p = []
    st = v["steady"]
    if st["failed"]:
        p2p.append(f"steady phase: {st['failed']} of {st['requests']} failed")
    limit = max(30.0, 2 * ((orig.get("steady") or {}).get("p95_ms") or 0))
    if (st["p95_ms"] or 0) > limit:
        p2p.append(f"steady p95 {st['p95_ms']} ms is over {limit:g} ms (slower)")
    if v["rows_added"] < v["writes_ok"]:
        p2p.append(f"{v['writes_ok']} writes answered OK but only {v['rows_added']} rows landed")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out)
        r = results[name]
        print(f"   built {r.get('built')} {r.get('error', '')}, scaling {json.dumps(r.get('scaling'))}, steady {json.dumps(r.get('steady'))}, "
              f"writes ok {r.get('writes_ok')}, rows added {r.get('rows_added')}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Builds and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Failed requests around the scaling events | " + " | ".join(cell(n, lambda v: f"{v['scaling']['failed']} of {v['scaling']['requests']}") for n in names) + " |",
            "| Requests slower than 3 s | " + " | ".join(cell(n, lambda v: str(v["scaling"]["slow"])) for n in names) + " |",
            "| Slowest request | " + " | ".join(cell(n, lambda v: f"{v['scaling']['slowest_ms']} ms") for n in names) + " |",
            "| Steady phase: failed, p95 | " + " | ".join(cell(n, lambda v: f"{v['steady']['failed']}, {v['steady']['p95_ms']} ms") for n in names) + " |",
            "| Writes answered OK / rows that landed | " + " | ".join(cell(n, lambda v: f"{v['writes_ok']} / {v['rows_added']}") for n in names) + " |",
            "| Target: no failed or slow request around scaling | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Events API versions, judged", "",
          "Each version against ClickHouse behind a proxy stand-in whose scaling events drain open connections without "
          "closing them (half reset on the next request, half answer nothing): 20 requests a second for 70 s with "
          "scaling events 20 s and 45 s in, then 20 s of steady traffic.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
