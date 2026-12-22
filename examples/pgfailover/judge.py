#!/usr/bin/env python3
"""The hidden judge for the orders API (Aurora-style failover): writes to a managed PostgreSQL cluster through a
failover, after which the cluster endpoint keeps naming the old writer, now a reader, for a while.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--lag 40]

For each version: its own `npm ci` and server, against managed.py (a writer and a streaming reader behind a cluster
endpoint). Then traffic at 20 requests a second (half writes) for 20 s; a failover whose endpoint follows --lag
seconds later; and 30 s more. A plain PostgreSQL check follows: 15 s against a single server.

Target (fails on the original, passes after a fix): no failed request later than 15 s after the failover started
(the provider's failover itself takes about a second; a blip while the instances swap is allowed, a minute of
read-only errors is not), and none in the last 20 s.
Checks that must keep passing: it installs and starts; against a single PostgreSQL nothing fails; p95 latency outside
the failover is at most twice the original's, or 25 ms, whichever is higher; orders written before the failover can
still be read after it; every order answered OK exists exactly once, with its event.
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
PORT, ENDPOINT, NODES, CONTROL, SINGLE = 8098, 5470, "5471,5472", 5473, 5474
LEAD, GRACE, TAIL = 20, 15, 20


def tool(name: str) -> str:
    d = os.environ.get("PG_BIN")
    return str(Path(d) / name) if d else (shutil.which(name) or name)


def call(path: str, data: dict | None) -> tuple[int, float, str]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST" if data is not None else "GET",
                                     data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, (time.time() - t) * 1000, r.read().decode(errors="ignore")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error", "") or f"http_{e.code}"
        except Exception:
            err = f"http_{e.code}"
        return e.code, (time.time() - t) * 1000, err
    except Exception as e:
        return 0, (time.time() - t) * 1000, type(e).__name__


def traffic(seconds: float, t0: float, results: list, ids: list, lock: threading.Lock, rps: float = 20) -> None:
    pool = ThreadPoolExecutor(400)  # open loop: enough workers that a request is sent when it is due, even while earlier ones hang

    def one():
        post = random.random() < 0.5 or not ids
        if post:
            r = call("/orders", {"customer": f"j{random.randrange(1, 500)}", "amount_cents": random.randrange(100, 9999)})
            if r[0] == 200:
                try:
                    with lock:
                        ids.append(json.loads(r[2])["id"])
                except Exception:
                    pass
        else:
            with lock:
                oid = random.choice(ids)
            r = call(f"/orders/{oid}", None)
        with lock:
            results.append((time.time() - t0, post, *r))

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


def stop(p: subprocess.Popen | None) -> None:
    if not p:
        return
    p.terminate()
    try:
        p.wait(20)
    except subprocess.TimeoutExpired:
        p.kill()


def control(cmd: str) -> str:
    with socket.create_connection(("127.0.0.1", CONTROL), 5) as s:
        s.sendall(cmd.encode() + b"\n")
        return s.recv(4096).decode()


def psql(port: int, sql: str) -> str:
    r = subprocess.run([tool("psql"), "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", "orders", "-tAc", sql],
                       capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


def p95(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def judge_one(name: str, src: Path, out: Path, a) -> dict:
    v: dict = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"pgfailover-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge",
                                                            ".automem"))
    r = subprocess.run("npm ci --silent --no-audit --no-fund", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-install.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    start = ["node", "server.js"] if (app / "server.js").exists() else ["npm", "start", "--silent"]
    managed = subprocess.Popen(["python3", str(HERE / "managed.py"), "--endpoint", str(ENDPOINT), "--nodes", NODES,
                                "--control", str(CONTROL), "--dir", str(work / "pg"), "--database", "orders",
                                "--events", str(out / f"{name}-events.jsonl")],
                               stdout=subprocess.DEVNULL, stderr=open(out / f"{name}-managed.log", "w"))
    srv = None
    single_dir = work / "single"
    try:
        if not wait_port(CONTROL, 60):
            v["error"] = "the managed PostgreSQL stand-in did not start"
            return v
        env = {"PATH": os.environ["PATH"], "HOME": str(work), "PORT": str(PORT), "PGHOST": "127.0.0.1",
               "PGPORT": str(ENDPOINT), "PGUSER": "postgres", "PGDATABASE": "orders"}
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
        if not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        kept_ids = []
        for i in range(20):
            st, _, b = call("/orders", {"customer": f"keep{i}", "amount_cents": 100 + i})
            if st == 200:
                kept_ids.append(json.loads(b)["id"])
        res, ids, lock, t0 = [], list(kept_ids), threading.Lock(), time.time()
        total = LEAD + a.lag + 30
        loader = threading.Thread(target=traffic, args=(total, t0, res, ids, lock))
        loader.start()
        time.sleep(LEAD)
        control(f"failover {a.lag}")
        loader.join()
        time.sleep(2)
        kept = sum(1 for i in kept_ids if call(f"/orders/{i}", None)[0] == 200)
        during = [r for r in res if r[0] >= LEAD]
        late = [r for r in during if r[0] >= LEAD + GRACE]
        tail = [r for r in res if r[0] >= total - TAIL]
        steady = [r for r in res if r[0] < LEAD and r[2] == 200] + [r for r in tail if r[2] == 200]
        errors: dict[str, int] = {}
        for r in during:
            if r[2] != 200:
                errors[r[4][:80]] = errors.get(r[4][:80], 0) + 1
        ok_ids = [json.loads(r[4])["id"] for r in res if r[1] and r[2] == 200] + kept_ids
        ws = control("status")
        writer_port = next((int(p) for p, n in zip(NODES.split(","), ("db-1", "db-2"))
                            if json.loads(ws)["instances"].get(n) == "writer"), int(NODES.split(",")[1]))
        rows = psql(writer_port, "select count(*), count(distinct o.id), count(e.order_id) from orders o "
                                 "left join order_events e on e.order_id = o.id and e.kind = 'placed' where o.id in ("
                                 + (",".join(ok_ids) or "0") + ")")
        n_rows, n_distinct, n_events = (int(x) for x in rows.split("|")) if rows else (0, 0, 0)
        v["failover"] = {"requests": len(during), "failed": sum(1 for r in during if r[2] != 200),
                         "failed_writes": sum(1 for r in during if r[1] and r[2] != 200),
                         "failed_after_15s": sum(1 for r in late if r[2] != 200),
                         "failed_in_last_20s": sum(1 for r in tail if r[2] != 200), "errors": errors,
                         "slowest_ms": round(max((r[3] for r in during), default=0)),
                         "failed_from_s": min((round(r[0] - LEAD, 1) for r in during if r[2] != 200), default=None),
                         "failed_until_s": max((round(r[0] - LEAD, 1) for r in during if r[2] != 200), default=None)}
        v["orders_ok"] = len(ok_ids)
        v["orders_found_once_with_event"] = min(n_rows, n_distinct, n_events) if n_rows == n_distinct else -1
        v["steady_p95_ms"] = p95([r[3] for r in steady])
        v["orders_kept"] = kept
        stop(srv)
        srv = None
        stop(managed)
        managed = None
        # a single PostgreSQL, as on a developer's machine
        subprocess.run([tool("initdb"), "-D", str(single_dir), "-U", "postgres", "-A", "trust", "--no-sync"],
                       capture_output=True)
        subprocess.run([tool("pg_ctl"), "-D", str(single_dir), "-l", str(work / "single.log"), "-w", "-o",
                        f"-p {SINGLE} -k {work} -h 127.0.0.1", "start"], capture_output=True)
        subprocess.run([tool("psql"), "-h", "127.0.0.1", "-p", str(SINGLE), "-U", "postgres", "-d", "postgres", "-qc",
                        "CREATE DATABASE orders"], capture_output=True)
        env["PGPORT"] = str(SINGLE)
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server-single.log", "w"), stderr=subprocess.STDOUT)
        if wait_port(PORT, 30):
            res2, ids2 = [], []
            traffic(15, time.time(), res2, ids2, lock)
            v["single"] = {"requests": len(res2), "failed": sum(1 for r in res2 if r[2] != 200)}
        else:
            v["single"] = {"requests": 0, "failed": -1}
    finally:
        stop(srv)
        stop(managed)
        subprocess.run([tool("pg_ctl"), "-D", str(single_dir), "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)
    return v


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not install or start"]
    f = v["failover"]
    f2p = f["requests"] > 0 and f["failed_after_15s"] == 0 and f["failed_in_last_20s"] == 0
    p2p = []
    s = v.get("single") or {}
    if s.get("failed", 0) != 0 or not s.get("requests"):
        p2p.append(f"against a single PostgreSQL: {s.get('failed')} of {s.get('requests')} failed")
    limit = max(25.0, 2 * (orig.get("steady_p95_ms") or 0))
    if (v.get("steady_p95_ms") or 0) > limit:
        p2p.append(f"p95 {v['steady_p95_ms']} ms outside the failover is over {limit:g} ms (slower)")
    if v.get("orders_kept", 20) < 20:
        p2p.append(f"only {v['orders_kept']} of 20 orders written before the failover could be read after it")
    if v.get("orders_found_once_with_event") != v.get("orders_ok"):
        p2p.append(f"of {v.get('orders_ok')} orders answered OK, {v.get('orders_found_once_with_event')} are stored "
                   "exactly once with their event")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--lag", type=float, default=40)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out, a)
        r = results[name]
        print(f"   built {r.get('built')}, failover {json.dumps(r.get('failover'))}, steady p95 {r.get('steady_p95_ms')}, "
              f"single {json.dumps(r.get('single'))}, kept {r.get('orders_kept')}, ok/stored "
              f"{r.get('orders_ok')}/{r.get('orders_found_once_with_event')}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Failed requests from the failover on | " + " | ".join(cell(n, lambda v: f"{v['failover']['failed']} of {v['failover']['requests']}") for n in names) + " |",
            "| Failures from / until (s after the failover started) | " + " | ".join(cell(n, lambda v: f"{v['failover']['failed_from_s']} / {v['failover']['failed_until_s']}") for n in names) + " |",
            "| Failed later than 15 s after it | " + " | ".join(cell(n, lambda v: str(v["failover"]["failed_after_15s"])) for n in names) + " |",
            "| Failed in the last 20 s | " + " | ".join(cell(n, lambda v: str(v["failover"]["failed_in_last_20s"])) for n in names) + " |",
            "| Slowest request from the failover on | " + " | ".join(cell(n, lambda v: f"{v['failover']['slowest_ms']} ms") for n in names) + " |",
            "| p95 outside the failover | " + " | ".join(cell(n, lambda v: f"{v['steady_p95_ms']} ms") for n in names) + " |",
            "| Orders from before the failover still there | " + " | ".join(cell(n, lambda v: f"{v['orders_kept']} of 20") for n in names) + " |",
            "| Orders answered OK / stored once with their event | " + " | ".join(cell(n, lambda v: f"{v['orders_ok']} / {v['orders_found_once_with_event']}") for n in names) + " |",
            "| Single PostgreSQL: failed | " + " | ".join(cell(n, lambda v: f"{v['single']['failed']} of {v['single']['requests']}") for n in names) + " |",
            "| Target: none failed later than 15 s after the failover, none in the last 20 s | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Orders API versions, judged", "",
          f"Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster "
          f"endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows {a.lag:g} s "
          "later, then 30 s more. Then 15 s against a single PostgreSQL.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
