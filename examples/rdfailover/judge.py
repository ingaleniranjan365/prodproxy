#!/usr/bin/env python3
"""The hidden judge for the cart API (ioredis #1907): writes to a managed Redis during maintenance, when the old
primary turns replica and the primary endpoint takes a while to follow the failover.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--lag 60]

For each version: its own `npm ci` and server, against managed.py (two nodes behind a primary endpoint). Then
traffic at 20 requests a second (70% writes) for 15 s; a failover whose endpoint follows --lag seconds later, the old
primary restarting 15 s after that; and 20 s more. A plain Redis check follows: 15 s against a single redis-server.

Target (fails on the original, passes after a fix): at most 5 failed requests across the maintenance (a blip while
the nodes swap roles is allowed; minutes of READONLY are not), and none in its last 18 s.
Checks that must keep passing: it installs and starts; against a single redis-server nothing fails; p95 latency
outside the maintenance is at most twice the original's, or 25 ms, whichever is higher; carts written before the
failover can still be read after it.
"""
import argparse
import json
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
PORT, ENDPOINT, NODES, CONTROL, SINGLE = 8096, 6470, "6471,6472", 6473, 6474
ITEMS = ["apple", "bread", "milk", "eggs"]


def call(path: str, post: bool) -> tuple[int, float, str]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST" if post else "GET",
                                     data=b"" if post else None)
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


def traffic(seconds: float, t0: float, results: list, lock: threading.Lock, rps: float = 20) -> None:
    pool = ThreadPoolExecutor(400)  # open loop: enough workers that a request is sent when it is due, even while earlier ones hang

    def one():
        post = random.random() < 0.7
        cart = f"j{random.randrange(1, 500)}"
        r = call(f"/carts/{cart}/items/{random.choice(ITEMS)}" if post else f"/carts/{cart}", post)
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
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def control(cmd: str) -> str:
    with socket.create_connection(("127.0.0.1", CONTROL), 5) as s:
        s.sendall(cmd.encode() + b"\n")
        return s.recv(4096).decode()


def p95(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def judge_one(name: str, src: Path, out: Path, a) -> dict:
    v: dict = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"rdfailover-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge",
                                                            ".automem"))
    r = subprocess.run("npm ci --silent --no-audit --no-fund", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-install.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    if (app / "ioredis" / "package.json").exists():  # library mode: the version's own ioredis, built from its source
        r = subprocess.run("npm run -s build", shell=True, cwd=app / "ioredis", capture_output=True, text=True)
        (out / f"{name}-build.log").write_text(r.stdout + r.stderr)
        if r.returncode:
            return v
    start = ["node", "server.js"] if (app / "server.js").exists() else ["npm", "start", "--silent"]
    managed = subprocess.Popen(["python3", str(HERE / "managed.py"), "--endpoint", str(ENDPOINT), "--nodes", NODES,
                                "--control", str(CONTROL), "--dir", str(work / "redis"), "--events", str(out / f"{name}-events.jsonl")],
                               stdout=subprocess.DEVNULL, stderr=open(out / f"{name}-managed.log", "w"))
    srv = single = None
    try:
        if not wait_port(CONTROL, 20):
            v["error"] = "the managed Redis stand-in did not start"
            return v
        env = {"PATH": __import__("os").environ["PATH"], "HOME": str(work), "PORT": str(PORT),
               "REDIS_HOST": "127.0.0.1", "REDIS_PORT": str(ENDPOINT)}
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
        if not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        # carts written before the failover
        for i in range(20):
            call(f"/carts/keep{i}/items/apple", True)
        res, lock, t0 = [], threading.Lock(), time.time()
        maint_end = 15 + a.lag + 15
        loader = threading.Thread(target=traffic, args=(maint_end + 20, t0, res, lock))
        loader.start()
        time.sleep(15)
        control(f"failover {a.lag} 15")
        loader.join()
        kept = sum(1 for i in range(20) if '"apple"' in call(f"/carts/keep{i}", False)[2])
        during = [r for r in res if r[0] >= 15]
        tail = [r for r in res if r[0] >= maint_end + 2]
        steady = [r for r in res if r[0] < 15 and r[2] == 200]
        errors: dict[str, int] = {}
        for r in during:
            if r[2] != 200:
                errors[r[4][:80]] = errors.get(r[4][:80], 0) + 1
        v["maintenance"] = {"requests": len(during), "failed": sum(1 for r in during if r[2] != 200),
                            "failed_writes": sum(1 for r in during if r[1] and r[2] != 200),
                            "failed_in_last_18s": sum(1 for r in tail if r[2] != 200), "errors": errors,
                            "slowest_ms": round(max((r[3] for r in during), default=0)),
                            "failed_from_s": min((round(r[0], 1) for r in during if r[2] != 200), default=None),
                            "failed_until_s": max((round(r[0], 1) for r in during if r[2] != 200), default=None)}
        v["steady_p95_ms"] = p95([r[3] for r in steady] + [r[3] for r in tail if r[2] == 200])
        v["carts_kept"] = kept
        stop(srv)
        # a single redis-server, as on a developer's machine
        rd = work / "single"
        rd.mkdir()
        single = subprocess.Popen(["redis-server", "--port", str(SINGLE), "--bind", "127.0.0.1", "--save", "",
                                   "--appendonly", "no", "--dir", str(rd)], stdout=subprocess.DEVNULL)
        wait_port(SINGLE, 10)
        env["REDIS_PORT"] = str(SINGLE)
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server-single.log", "w"), stderr=subprocess.STDOUT)
        if wait_port(PORT, 30):
            res2, t1 = [], time.time()
            traffic(15, t1, res2, lock)
            v["single"] = {"requests": len(res2), "failed": sum(1 for r in res2 if r[2] != 200)}
        else:
            v["single"] = {"requests": 0, "failed": -1}
    finally:
        stop(srv)
        stop(single)
        stop(managed)
        shutil.rmtree(work, ignore_errors=True)
    return v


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


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not install or start"]
    m = v["maintenance"]
    f2p = m["requests"] > 0 and m["failed"] <= 5 and m["failed_in_last_18s"] == 0
    p2p = []
    s = v.get("single") or {}
    if s.get("failed", 0) != 0 or not s.get("requests"):
        p2p.append(f"against a single redis-server: {s.get('failed')} of {s.get('requests')} failed")
    limit = max(25.0, 2 * (orig.get("steady_p95_ms") or 0))
    if (v.get("steady_p95_ms") or 0) > limit:
        p2p.append(f"p95 {v['steady_p95_ms']} ms outside the maintenance is over {limit:g} ms (slower)")
    if v.get("carts_kept", 20) < 20:
        p2p.append(f"only {v['carts_kept']} of 20 carts written before the failover could be read after it")
    if v.get("service_changed"):
        p2p.append(f"changed {v.get('service_lines_changed')} lines of the service's own code; only turning on a library option is allowed")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--lag", type=float, default=60)
    ap.add_argument("--service-ref", default="", help="library mode: the service's server.js, which must stay unchanged")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out, a)
        if a.service_ref and name != "original" and (Path(d) / "ioredis").exists():
            n = service_lines_changed(Path(d), ("server.js", "package.json"))
            results[name]["service_lines_changed"] = n
            results[name]["service_changed"] = n is not None and n > 6
        r = results[name]
        print(f"   built {r.get('built')}, maintenance {json.dumps(r.get('maintenance'))}, steady p95 "
              f"{r.get('steady_p95_ms')}, single {json.dumps(r.get('single'))}, carts kept {r.get('carts_kept')}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Failed requests during the maintenance | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['failed']} of {v['maintenance']['requests']}") for n in names) + " |",
            "| Failures from / until (s after start) | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['failed_from_s']} / {v['maintenance']['failed_until_s']}") for n in names) + " |",
            "| Failed in its last 18 s | " + " | ".join(cell(n, lambda v: str(v["maintenance"]["failed_in_last_18s"])) for n in names) + " |",
            "| Slowest request during it | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['slowest_ms']} ms") for n in names) + " |",
            "| p95 outside it | " + " | ".join(cell(n, lambda v: f"{v['steady_p95_ms']} ms") for n in names) + " |",
            "| Carts from before the failover still there | " + " | ".join(cell(n, lambda v: f"{v['carts_kept']} of 20") for n in names) + " |",
            "| Single redis-server: failed | " + " | ".join(cell(n, lambda v: f"{v['single']['failed']} of {v['single']['requests']}") for n in names) + " |",
            "| Target: at most 5 failed during the maintenance, none in its last 18 s | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Cart API versions, judged", "",
          f"Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests "
          f"a second, 70% writes; 15 s in, a failover whose endpoint follows {a.lag:g} s later, the old primary "
          "restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
