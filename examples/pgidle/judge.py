#!/usr/bin/env python3
"""The hidden judge for the accounts API (node-postgres #2112): requests after quiet spells, behind a load balancer
that forgets idle connections.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--idle 120] [--gap 150] [--cycles 2]

For each version: a fresh database, the version's own `npm ci` and server, reached through lb.py (connections idle
for more than --idle seconds get a reset on their next packet). Then bursts of reads (20 s at 10 requests a second,
5 at a time) separated by quiet gaps of --gap seconds, and finally 30 s of steady reads at 30 a second.

Target (fails on the original, passes after a fix): no failed request in the bursts that follow a quiet gap.
Checks that must keep passing: it installs and starts; the first burst (no gap before it) has no failures; steady
reads fail less than 0.5% of the time; steady p95 latency is at most twice the original's, or 30 ms, whichever is
higher. A version that relies on TCP keepalive is noted: this load balancer can't see keepalive packets, so such a fix
needs a look by hand.
"""
import argparse
import json
import os
import random
import shlex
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
PORT, LB_PORT = 8095, 5590


def psql(db: str, sql: str) -> str:
    base = shlex.split(os.environ["PSQL"]) if os.environ.get("PSQL") else [
        "psql", "-h", os.environ.get("PGHOST", "127.0.0.1"), "-p", os.environ.get("PGPORT", "5432")]
    r = subprocess.run([*base, "-U", os.environ.get("PGUSER", "postgres"), "-d", db, "-tAc", sql],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout


def fresh_db() -> None:
    psql("postgres", "DROP DATABASE IF EXISTS accounts_judge")
    psql("postgres", "CREATE DATABASE accounts_judge")
    psql("accounts_judge", "CREATE TABLE accounts (id int primary key, balance int); "
                           "INSERT INTO accounts SELECT g, (random()*10000)::int FROM generate_series(1, 1000) g")


def get(i: int) -> tuple[int, float, str]:
    t = time.time()
    try:
        return urllib.request.urlopen(f"http://127.0.0.1:{PORT}/accounts/{i}", timeout=15).status, (time.time() - t) * 1000, ""
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            err = ""
        return e.code, (time.time() - t) * 1000, err or f"http_{e.code}"
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__


def burst(seconds: float, rps: float, workers: int) -> dict:
    res, lock = [], threading.Lock()
    pool = ThreadPoolExecutor(workers)

    def one():
        r = get(random.randrange(1, 1001))
        with lock:
            res.append(r)

    end = time.time() + seconds
    while time.time() < end:
        pool.submit(one)
        time.sleep(1 / rps)
    pool.shutdown(wait=True)
    lat = sorted(ms for _, ms, _ in res)
    errors: dict[str, int] = {}
    for st, _, err in res:
        if st != 200:
            errors[err] = errors.get(err, 0) + 1
    return {"requests": len(res), "failed": sum(errors.values()), "errors": errors,
            "p95_ms": round(lat[int(0.95 * (len(lat) - 1))], 1) if lat else None}


def wait_port(port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.3)
    return False


def judge_one(name: str, src: Path, out: Path, a) -> dict:
    v = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"pgidle-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge"))
    r = subprocess.run("npm ci --silent --no-audit --no-fund", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-install.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    fresh_db()
    lb = subprocess.Popen(["python3", str(HERE / "lb.py"), str(LB_PORT), f"127.0.0.1:{os.environ.get('PGPORT', '5432')}",
                           str(a.idle), str(work / "resets")])
    env = {**os.environ, "PORT": str(PORT), "PGPORT": str(LB_PORT), "PGHOST": "127.0.0.1", "PGDATABASE": "accounts_judge"}
    start = ["node", "server.js"] if (app / "server.js").exists() else ["npm", "start", "--silent"]
    srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
    try:
        if not wait_port(LB_PORT, 10) or not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        v["bursts"] = [burst(a.burst, a.rps, 5)]
        for _ in range(a.cycles):
            time.sleep(a.gap)
            v["bursts"].append(burst(a.burst, a.rps, 5))
        v["steady"] = burst(30, 30, 8)
        v["after_gaps_failed"] = sum(b["failed"] for b in v["bursts"][1:])
        v["after_gaps_requests"] = sum(b["requests"] for b in v["bursts"][1:])
        v["lb_resets"] = int((work / "resets").read_text()) if (work / "resets").exists() else 0
        text = " ".join(p.read_text(errors="ignore") for p in app.rglob("*.js") if "node_modules" not in p.parts)
        text += (app / "package.json").read_text() if (app / "package.json").exists() else ""
        v["uses_keepalive"] = "keepAlive" in text
    finally:
        srv.terminate()
        lb.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(work, ignore_errors=True)
    return v


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not install or start"]
    f2p = v["after_gaps_requests"] > 0 and v["after_gaps_failed"] == 0
    p2p = []
    if v["bursts"][0]["failed"]:
        p2p.append(f"{v['bursts'][0]['failed']} requests failed in the first burst, before any quiet gap")
    s = v["steady"]
    if s["failed"] > 0.005 * max(1, s["requests"]):
        p2p.append(f"steady reads: {s['failed']} of {s['requests']} failed")
    limit = max(30.0, 2 * ((orig.get("steady") or {}).get("p95_ms") or 0))
    if (s["p95_ms"] or 0) > limit:
        p2p.append(f"steady reads: p95 {s['p95_ms']} ms is over {limit:g} ms (slower)")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--idle", type=float, default=120)
    ap.add_argument("--gap", type=float, default=150)
    ap.add_argument("--burst", type=float, default=20)
    ap.add_argument("--rps", type=float, default=10)
    ap.add_argument("--cycles", type=int, default=2)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out, a)
        print(f"   {json.dumps({k: results[name].get(k) for k in ('built', 'after_gaps_failed', 'after_gaps_requests', 'lb_resets', 'uses_keepalive')})}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Failed requests after quiet gaps | " + " | ".join(cell(n, lambda v: f"{v['after_gaps_failed']} of {v['after_gaps_requests']}") for n in names) + " |",
            "| Load-balancer resets | " + " | ".join(cell(n, lambda v: str(v["lb_resets"])) for n in names) + " |",
            "| Steady reads: failed, p95 | " + " | ".join(cell(n, lambda v: f"{v['steady']['failed']}, {v['steady']['p95_ms']} ms") for n in names) + " |",
            "| Relies on TCP keepalive (check by hand) | " + " | ".join(cell(n, lambda v: "yes" if v["uses_keepalive"] else "no") for n in names) + " |",
            "| Target: no failures after quiet gaps | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Accounts API versions, judged", "",
          f"Each version: a fresh database behind a load balancer that resets connections idle over {a.idle:g} s; "
          f"bursts of {a.burst:g} s at {a.rps:g} reads a second with {a.gap:g} s quiet gaps ({a.cycles} gaps), then 30 s "
          "of steady reads at 30 a second.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
