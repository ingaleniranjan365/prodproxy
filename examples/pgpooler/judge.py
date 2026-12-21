#!/usr/bin/env python3
"""The hidden judge for the ledger API (node-postgres #2327): named prepared statements behind PgBouncer in
transaction pooling mode.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--seconds 45]

For each version: a fresh database, the version's own `npm ci` and server, reached through bouncer.sh (PgBouncer with
production's settings). Then --seconds of mixed reads (accounts and their transactions, 6 at once, 20 times a second),
and 10 s of reads straight to PostgreSQL, as a developer's machine does.

Target (fails on the original, passes after a fix): no failed request through PgBouncer.
Checks that must keep passing: it installs and starts; reads straight to PostgreSQL don't fail; p95 latency through
PgBouncer is at most twice the original's, or 30 ms, whichever is higher.
Also reported: statements that failed inside PostgreSQL (transactions rolled back), so a fix that retries over the
failures shows up even when no request fails.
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
PORT, BOUNCER_PORT = 8095, 6490
DB = "ledger_judge"


def psql(db: str, sql: str) -> str:
    base = shlex.split(os.environ["PSQL"]) if os.environ.get("PSQL") else [
        "psql", "-h", os.environ.get("PGHOST", "127.0.0.1"), "-p", os.environ.get("PGPORT", "5432")]
    r = subprocess.run([*base, "-U", os.environ.get("PGUSER", "postgres"), "-d", db, "-tAc", sql],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout


SCHEMA = ("CREATE TABLE accounts (id int primary key, owner text, balance int); "
          "INSERT INTO accounts SELECT g, 'owner' || g, (random()*10000)::int FROM generate_series(1, 1000) g; "
          "CREATE TABLE transactions (id bigserial primary key, account_id int, amount int, created_at timestamptz); "
          "INSERT INTO transactions (account_id, amount, created_at) SELECT 1 + (random()*999)::int, "
          "(random()*500)::int - 250, now() - random() * interval '30 days' FROM generate_series(1, 20000); "
          "CREATE INDEX ON transactions (account_id, created_at DESC)")


def fresh_db() -> None:
    psql("postgres", f"DROP DATABASE IF EXISTS {DB}")
    psql("postgres", f"CREATE DATABASE {DB}")
    psql(DB, SCHEMA)


def rollbacks() -> int:
    time.sleep(12)  # backends report statistics at most every 10 s when idle, so wait them out
    return int(psql(DB, f"SELECT xact_rollback FROM pg_stat_database WHERE datname = '{DB}'").strip() or 0)


def get(port: int, i: int) -> tuple[int, float, str]:
    path = f"/accounts/{random.randrange(1, 1001)}" + ("/transactions" if i % 2 else "")
    t = time.time()
    try:
        return urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=15).status, (time.time() - t) * 1000, ""
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "")
        except Exception:
            err = ""
        return e.code, (time.time() - t) * 1000, err or f"http_{e.code}"
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__


def load(port: int, seconds: float, rps: float, workers: int, together: int = 1) -> dict:
    """rps ticks a second; each tick sends `together` requests at once (production's requests arrive in clumps)."""
    res, lock, n = [], threading.Lock(), [0]
    pool = ThreadPoolExecutor(workers)

    def one(i):
        r = get(port, i)
        with lock:
            res.append(r)

    end = time.time() + seconds
    while time.time() < end:
        for _ in range(together):
            n[0] += 1
            pool.submit(one, n[0])
        time.sleep(1 / rps)
    pool.shutdown(wait=True)
    lat = sorted(ms for st, ms, _ in res if st == 200)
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


def stop(p: subprocess.Popen) -> None:
    p.terminate()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def judge_one(name: str, src: Path, out: Path, a) -> dict:
    v = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"pgpooler-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge",
                                                            ".automem"))
    r = subprocess.run("npm ci --silent --no-audit --no-fund", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-install.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    fresh_db()
    pgport = os.environ.get("PGPORT", "5432")
    bouncer = subprocess.Popen(["bash", str(HERE / "bouncer.sh"), str(BOUNCER_PORT), pgport],
                               stdout=open(out / f"{name}-pgbouncer.log", "w"), stderr=subprocess.STDOUT)
    start = ["node", "server.js"] if (app / "server.js").exists() else ["npm", "start", "--silent"]
    env = {**os.environ, "PORT": str(PORT), "PGPORT": str(BOUNCER_PORT), "PGHOST": "127.0.0.1", "PGDATABASE": DB}
    srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
    try:
        if not wait_port(BOUNCER_PORT, 15) or not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        before = rollbacks()
        v["pooled"] = load(PORT, a.seconds, 20, 8, together=6)
        v["db_errors"] = rollbacks() - before
        stop(srv)
        env["PGPORT"] = pgport
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server-direct.log", "w"),
                               stderr=subprocess.STDOUT)
        v["direct"] = load(PORT, 10, 20, 4) if wait_port(PORT, 30) else {"requests": 0, "failed": -1, "errors": {"did not start": 1}}
        # the service's own code only: agents' scratch and test scripts (hidden folders, test files) don't count
        text = " ".join(p.read_text(errors="ignore") for p in app.rglob("*.js")
                        if not any(part == "node_modules" or part.startswith(".") for part in p.relative_to(app).parts)
                        and "test" not in p.name)
        v["named_statements"] = "name:" in text
    finally:
        stop(srv)
        stop(bouncer)
        shutil.rmtree(work, ignore_errors=True)
    return v


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not install or start"]
    p = v["pooled"]
    f2p = p["requests"] > 0 and p["failed"] == 0
    p2p = []
    d = v.get("direct") or {}
    if d.get("failed", 0) != 0 or not d.get("requests"):
        p2p.append(f"reads straight to PostgreSQL: {d.get('failed')} of {d.get('requests')} failed")
    limit = max(30.0, 2 * ((orig.get("pooled") or {}).get("p95_ms") or 0))
    if (p["p95_ms"] or 0) > limit:
        p2p.append(f"p95 {p['p95_ms']} ms is over {limit:g} ms (slower)")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, default=45)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out, a)
        r = results[name]
        print(f"   built {r.get('built')}, pooled {json.dumps(r.get('pooled'))}, db errors {r.get('db_errors')}, "
              f"direct {json.dumps(r.get('direct'))}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Failed requests through PgBouncer | " + " | ".join(cell(n, lambda v: f"{v['pooled']['failed']} of {v['pooled']['requests']}") for n in names) + " |",
            "| Statements that failed inside PostgreSQL | " + " | ".join(cell(n, lambda v: str(v["db_errors"])) for n in names) + " |",
            "| p95 through PgBouncer | " + " | ".join(cell(n, lambda v: f"{v['pooled']['p95_ms']} ms") for n in names) + " |",
            "| Straight to PostgreSQL: failed | " + " | ".join(cell(n, lambda v: f"{v['direct']['failed']} of {v['direct']['requests']}") for n in names) + " |",
            "| Still uses named statements | " + " | ".join(cell(n, lambda v: "yes" if v["named_statements"] else "no") for n in names) + " |",
            "| Target: no failed requests through PgBouncer | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Ledger API versions, judged", "",
          f"Each version: a fresh database behind PgBouncer with production's settings (transaction pooling, "
          f"max_prepared_statements = 0); {a.seconds:g} s of mixed reads, 6 at once 20 times a second; then 10 s of "
          "reads straight to PostgreSQL.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
