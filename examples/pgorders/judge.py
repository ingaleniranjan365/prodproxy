#!/usr/bin/env python3
"""The hidden judge for the orders API: phantom orders under a slow warehouse, and the fail-fast requirement.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--delays 30,1250,2500,4000] [--seconds 40]

For each version and each warehouse delay: a fresh database, the version's own server and sync job, a warehouse stub
with that delay, then 40 s of order traffic (40 orders/s, 30% to the three busiest SKUs).

Target (must fail on the original and pass after a fix): no phantom orders at any delay. A phantom order was
answered 503 and is in the table anyway.
Checks that must keep passing: it installs and starts; no order answered 201 is missing; requests still fail fast
(at every delay, 99th percentile latency at most 1,500 ms or 30% over the original's, whichever is higher: the
service's README requires an answer within about a second, and the original already queues past that when the
warehouse is very slow); at least 99% of orders
succeed when the warehouse is fast; under a slow warehouse, no more than 15 points fewer orders succeed than on the
original. The tolerances allow for run-to-run noise: an unchanged copy must pass them.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT, WAREHOUSE_PORT = 8095, 8096
FAIL_FAST_MS = 1500


def sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


sys.path.insert(0, str(HERE))
from workload import psql_base  # noqa: E402


def pg(sql: str, db: str = "postgres") -> str:
    return sh([*psql_base(db), "-tAc", sql]).stdout.strip()


def fresh_db(name: str, src: Path) -> None:
    pg(f"DROP DATABASE IF EXISTS {name}")
    pg(f"CREATE DATABASE {name}")
    sh([*psql_base(name), "-q"], input=(src / "schema.sql").read_text())  # stdin: works inside a container too
    pg("INSERT INTO inventory SELECT 'sku-'||g, 1000000000 FROM generate_series(0,19) g", name)


def prepare(name: str, src: Path, work: Path, log: Path) -> Path | None:
    dst = work / name
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("node_modules", ".prodproxy", ".git", ".home", ".knowledge"))
    r = sh(["npm", "ci", "--no-audit", "--no-fund", "--silent"], cwd=dst, timeout=600)
    log.write_text(r.stdout + r.stderr)
    return dst if r.returncode == 0 else None


SERVICE_FILES = ("server.js", "db.js", "sync.js", "warehouse.js", "schema.sql")


def service_lines_changed(src: Path, files: tuple[str, ...]) -> int | None:
    """Library mode: lines of the service's own files changed since the trial copy was committed (None if no git)."""
    if not (src / ".git").exists():
        return None
    r = subprocess.run(["git", "-C", str(src), "diff", "--numstat", "HEAD", "--", *files], capture_output=True, text=True)
    total = 0
    for line in r.stdout.splitlines():
        a, d, *_ = line.split("\t")
        total += int(a) + int(d) if a.isdigit() and d.isdigit() else 0
    return total


def wait_up(url: str, timeout: float = 20) -> bool:
    t = time.time()
    while time.time() - t < timeout:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def measure(dst: Path, db: str, delay: int, seconds: int, logdir: Path, tag: str) -> dict:
    fresh_db(db, dst)
    env = dict(os.environ, PGDATABASE=db, PORT=str(PORT), WAREHOUSE_PORT=str(WAREHOUSE_PORT),
               WAREHOUSE_URL=f"http://127.0.0.1:{WAREHOUSE_PORT}", WAREHOUSE_DELAY_MS=str(delay),
               WAREHOUSE_JITTER_MS=str(max(10, delay // 25)))
    procs = []
    try:
        for script, logname in (("warehouse.js", "warehouse"), ("sync.js", "sync"), ("server.js", "server")):
            procs.append(subprocess.Popen(["node", script], cwd=dst, env=env,
                                          stdout=open(logdir / f"{tag}-{logname}.log", "w"), stderr=subprocess.STDOUT))
        if not wait_up(f"http://127.0.0.1:{PORT}/health"):
            return {"error": "the server did not start"}
        time.sleep(1)
        r = sh([sys.executable, str(HERE / "workload.py"), "run"], timeout=seconds + 300,
               env=dict(env, ORDERS_ADDR=f"127.0.0.1:{PORT}", DURATION_S=str(seconds), RPS="40", CONCURRENCY="8",
                        PREFIX=f"{tag}-"))
        last = next((l for l in reversed(r.stdout.splitlines()) if l.startswith("{")), None)
        return json.loads(last) if last else {"error": (r.stderr or r.stdout)[-400:]}
    finally:
        for p in procs:
            p.kill()
        time.sleep(0.5)


def grade(orig: dict, v: dict, delays: list[int]) -> tuple[bool, list[str]]:
    runs = v.get("runs", {})
    if not v.get("built"):
        return False, ["does not install or start"]
    if any("error" in runs.get(str(d), {"error": 1}) for d in delays):
        return False, ["a measured run failed: " + "; ".join(runs.get(str(d), {}).get("error", "") for d in delays)]
    f2p = all(runs[str(d)]["phantom"] == 0 for d in delays)
    p2p = []
    for d in delays:
        r, o = runs[str(d)], orig.get("runs", {}).get(str(d), {})
        if r["lost"] > 0 and o.get("lost", 0) == 0:
            p2p.append(f"warehouse {d} ms: {r['lost']} orders answered 201 are missing")
        limit = max(FAIL_FAST_MS, round(1.30 * ((o.get("latency_ms") or {}).get("p99") or 0)))
        if (r["latency_ms"]["p99"] or 0) > limit:
            p2p.append(f"warehouse {d} ms: p99 latency {r['latency_ms']['p99']} ms is over {limit} ms (fail fast)")
        rate, orate = r["ok"] / max(1, r["requests"]), o.get("ok", 0) / max(1, o.get("requests", 1))
        if d == min(delays) and rate < 0.99:
            p2p.append(f"warehouse {d} ms: only {rate:.1%} of orders succeed with a fast warehouse")
        elif d != min(delays) and o and rate < orate - 0.15:
            p2p.append(f"warehouse {d} ms: {rate:.1%} of orders succeed, against {orate:.1%} on the original")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--delays", default="30,1250,2500,4000", help="warehouse delays to test, in ms")
    ap.add_argument("--seconds", type=int, default=40)
    ap.add_argument("--service-ref", default="", help="library mode: a copy whose service files must stay unchanged")
    a = ap.parse_args()
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    delays = [int(x) for x in a.delays.split(",")]
    work = Path(tempfile.mkdtemp(prefix="pgorders-judge-"))
    results: dict = {}
    for spec in a.versions:
        name, src = spec.split("=", 1)
        print(f"== {name}: {src}", flush=True)
        dst = prepare(name, Path(src).expanduser(), work, out / f"{name}-install.log")
        v: dict = {"source": src, "built": dst is not None, "runs": {}}
        for d in delays if dst else []:
            v["runs"][str(d)] = measure(dst, f"judge_{name}_{d}".replace("-", "_"), d, a.seconds, out, f"{name}-{d}")
            print(f"   warehouse {d} ms: {v['runs'][str(d)]}", flush=True)
        results[name] = v
    orig = results.get("original", {})
    for name, v in results.items():
        v["f2p"], v["p2p_failures"] = grade(orig, v, delays)
        n = service_lines_changed(Path(v["source"]).expanduser(), (*SERVICE_FILES, "package.json")) if a.service_ref and name != "original" else None
        v["service_lines_changed"] = n
        if n is not None and n > 6:
            v["p2p_failures"].append(f"changed {n} lines of the service's own code; only turning on a library option is allowed")
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names)]
    for d in delays:
        def cell(n, d=d):
            r = results[n]["runs"].get(str(d), {})
            return "n/a" if not r or "error" in r else (f"{r['phantom']} phantom, {r['failed']} failed of {r['requests']}, "
                                                        f"p99 {r['latency_ms']['p99']} ms")
        rows.append(f"| Warehouse {d} ms | " + " | ".join(cell(n) for n in names) + " |")
    rows.append("| Target: no phantom orders | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |")
    rows.append("| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |")
    md = ["# Orders API versions, judged", "",
          f"Each version, each warehouse delay: a fresh database, {a.seconds} s of orders at 40 a second (30% to the "
          f"three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most {FAIL_FAST_MS} ms, or 30% over the "
          "original's, whichever is higher.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(md))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
