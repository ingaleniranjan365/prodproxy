#!/usr/bin/env python3
"""The hidden judge for the points API (ioredis #2130): credits during a managed Redis's maintenance restart, sent the
way the mobile app sends them (a failed credit is tried again a second later with the same X-Request-Id, up to 3
attempts; the app gives up on an attempt after 5 s).

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT [--down 12]

For each version: its own `npm ci` and server, against managed.py (one Redis node). Traffic at 20 purchases a second
(80% credits) for 15 s, then the node restarts and stays down --down seconds, then 25 s more. At the end every
member's balance is read back and compared with the credits the app saw succeed. Then 15 s against a plain
redis-server that never restarts.

Each member's k-th credit is worth 4**k points, so the balance, read in base 4, says how many times each credit was
applied.

Target (fails on the original, passes after a fix): at most 2 purchases credited twice or more (a credit in flight at
the very moment the node goes down can't always be told apart), no credit the app saw succeed missing, and every
credit sent from 5 s after the node is back succeeds. A credit applied once after the app gave up on it is reported
but not graded: the purchase did happen.
Checks that must keep passing: it installs and starts; against the plain redis-server every credit succeeds and
every balance is exact; p95 latency outside the maintenance is at most twice the original's, or 25 ms, whichever is
higher.
"""
import argparse
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workload  # noqa: E402  (the app's client: same retries as production)

PORT, NODE, CONTROL, SINGLE = 8097, 6480, 6481, 6482


MEMBERS, SLOTS = 600, 5  # each member's k-th credit is 4**k points, so a balance read in base 4 says how many times
                         # each credit was applied (at most 3 attempts, so a digit never carries)


def traffic(seconds: float, t0: float, ops: list, attempts: list, lock: threading.Lock, prefix: str, rps: float = 20) -> None:
    pool = ThreadPoolExecutor(600)  # open loop: a purchase is sent when it is due, even while earlier ones wait
    addr = f"127.0.0.1:{PORT}"
    used: dict[str, int] = {}

    def record(t, method, st, ms, err, rid, attempt):
        with lock:
            attempts.append((t - t0, method, st, ms, err, attempt))

    def one():
        if random.random() < 0.8:
            with lock:
                free = [m for m in range(1, MEMBERS + 1) if used.get(f"{prefix}{m}", 0) < SLOTS]
                if not free:
                    return
                member = f"{prefix}{random.choice(free)}"
                k = used.get(member, 0)
                used[member] = k + 1
            sent = time.time() - t0
            ok = workload.credit(addr, member, 4 ** k, record)
            with lock:
                ops.append((sent, member, k, ok))
        else:
            member = f"{prefix}{random.randrange(1, MEMBERS + 1)}"
            t = time.time()
            st, ms, err, _ = workload.http(addr, "GET", f"/members/{member}/points", "judge")
            record(t, "GET", st, ms, err, "judge", 1)

    end = time.time() + seconds
    while time.time() < end:
        pool.submit(one)
        time.sleep(1 / rps)
    pool.shutdown(wait=True)


def reconcile(ops: list) -> dict:
    """How many times each credit was applied, read from the balance's base-4 digits."""
    by_member: dict[str, list] = {}
    for _, member, k, ok in ops:
        by_member.setdefault(member, []).append((k, ok))
    dup = lost = applied_after_failure = unreadable = stray = 0
    for member, credits in by_member.items():
        got = workload.balance(f"127.0.0.1:{PORT}", member)
        if got is None:
            unreadable += 1
            continue
        digits = [(got // 4 ** k) % 4 for k in range(SLOTS + 1)]
        sent = {k for k, _ in credits}
        stray += sum(1 for k, d in enumerate(digits) if d and k not in sent)
        for k, ok in credits:
            d = digits[k]
            dup += d >= 2
            lost += ok and d == 0
            applied_after_failure += (not ok) and d >= 1
    return {"members": len(by_member), "credits": len(ops), "credited_twice_or_more": dup,
            "acknowledged_but_missing": lost, "applied_after_the_app_gave_up": applied_after_failure,
            "unexplained": stray, "unreadable": unreadable}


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


def p95(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def judge_one(name: str, src: Path, out: Path, a) -> dict:
    v: dict = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"rdpoints-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge",
                                                            ".automem", ".scratch"))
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
    managed = subprocess.Popen(["python3", str(HERE / "managed.py"), "--port", str(NODE), "--control", str(CONTROL),
                                "--dir", str(work / "redis"), "--events", str(out / f"{name}-events.jsonl")],
                               stdout=subprocess.DEVNULL, stderr=open(out / f"{name}-managed.log", "w"))
    srv = single = None
    try:
        if not wait_port(CONTROL, 20):
            v["error"] = "the managed Redis stand-in did not start"
            return v
        env = {"PATH": os.environ["PATH"], "HOME": str(work), "PORT": str(PORT), "REDIS_HOST": "127.0.0.1",
               "REDIS_PORT": str(NODE)}
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
        if not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        ops, attempts, lock, t0 = [], [], threading.Lock(), time.time()
        back = 15 + a.down
        loader = threading.Thread(target=traffic, args=(back + 25, t0, ops, attempts, lock, "j"))
        loader.start()
        time.sleep(15)
        with socket.create_connection(("127.0.0.1", CONTROL), 30) as s:
            s.sendall(f"maintenance {a.down}\n".encode())
            s.recv(100)
        loader.join()
        time.sleep(3)
        v["balances"] = reconcile(ops)
        late = [o for o in ops if o[0] >= back + 5]
        v["maintenance"] = {"credits": len(ops), "credits_failed": sum(1 for o in ops if not o[3]),
                            "credits_failed_after_recovery": sum(1 for o in late if not o[3]),
                            "retries": sum(1 for x in attempts if x[5] > 1),
                            "errors": {}, "slowest_ms": round(max((x[3] for x in attempts), default=0))}
        for x in attempts:
            if x[2] != 200:
                k = (x[4] or f"http_{x[2]}")[:80]
                v["maintenance"]["errors"][k] = v["maintenance"]["errors"].get(k, 0) + 1
        v["steady_p95_ms"] = p95([x[3] for x in attempts if (x[0] < 14 or x[0] >= back + 5) and x[2] == 200])
        stop(srv)
        # a plain redis-server that never restarts, as on a developer's machine
        rd = work / "single"
        rd.mkdir()
        single = subprocess.Popen(["redis-server", "--port", str(SINGLE), "--bind", "127.0.0.1", "--save", "",
                                   "--appendonly", "no", "--dir", str(rd)], stdout=subprocess.DEVNULL)
        wait_port(SINGLE, 10)
        env["REDIS_PORT"] = str(SINGLE)
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server-single.log", "w"), stderr=subprocess.STDOUT)
        if wait_port(PORT, 30):
            ops2, att2 = [], []
            traffic(15, time.time(), ops2, att2, lock, "s")
            v["single"] = {"credits": len(ops2), "failed": sum(1 for o in ops2 if not o[3]), "balances": reconcile(ops2)}
        else:
            v["single"] = {"credits": 0, "failed": -1}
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
        ad, de, *_ = line.split("\t")
        total += int(ad) + int(de) if ad.isdigit() and de.isdigit() else 0
    return total


def grade(orig: dict, v: dict) -> tuple[bool, list[str]]:
    if not v.get("built"):
        return False, ["does not install or start"]
    b, m = v["balances"], v["maintenance"]
    f2p = (m["credits"] > 0 and b["credited_twice_or_more"] <= 2 and b["acknowledged_but_missing"] == 0
           and b["unexplained"] == 0 and b["unreadable"] == 0 and m["credits_failed_after_recovery"] == 0)
    p2p = []
    s = v.get("single") or {}
    sb = s.get("balances") or {}
    if s.get("failed", 0) != 0 or not s.get("credits"):
        p2p.append(f"against a plain redis-server: {s.get('failed')} of {s.get('credits')} credits failed")
    if sb.get("credited_twice_or_more") or sb.get("acknowledged_but_missing") or sb.get("unexplained") or sb.get("unreadable"):
        p2p.append(f"against a plain redis-server, balances are off: {json.dumps(sb)}")
    limit = max(25.0, 2 * (orig.get("steady_p95_ms") or 0))
    if (v.get("steady_p95_ms") or 0) > limit:
        p2p.append(f"p95 {v['steady_p95_ms']} ms outside the maintenance is over {limit:g} ms (slower)")
    if v.get("service_changed"):
        p2p.append(f"changed {v.get('service_lines_changed')} lines of the service's own code; only turning on a library option is allowed")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--down", type=float, default=12)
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
        print(f"   built {r.get('built')}, balances {json.dumps(r.get('balances'))}, maintenance {json.dumps(r.get('maintenance'))}, "
              f"steady p95 {r.get('steady_p95_ms')}, single {json.dumps(r.get('single'))}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Purchases credited twice or more | " + " | ".join(cell(n, lambda v: f"{v['balances']['credited_twice_or_more']} of {v['balances']['credits']}") for n in names) + " |",
            "| Credits the app saw succeed but missing | " + " | ".join(cell(n, lambda v: str(v["balances"]["acknowledged_but_missing"])) for n in names) + " |",
            "| Credits applied after the app gave up (not graded) | " + " | ".join(cell(n, lambda v: str(v["balances"]["applied_after_the_app_gave_up"])) for n in names) + " |",
            "| Credits that failed (after the app's retries) | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['credits_failed']} of {v['maintenance']['credits']}") for n in names) + " |",
            "| Credits that failed from 5 s after the node was back | " + " | ".join(cell(n, lambda v: str(v["maintenance"]["credits_failed_after_recovery"])) for n in names) + " |",
            "| p95 outside the maintenance | " + " | ".join(cell(n, lambda v: f"{v['steady_p95_ms']} ms") for n in names) + " |",
            "| Plain redis-server: credits failed | " + " | ".join(cell(n, lambda v: f"{v['single']['failed']} of {v['single']['credits']}") for n in names) + " |",
            "| Target: at most 2 purchases credited twice, none missing, none failing after recovery | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Points API versions, judged", "",
          f"Each version against a managed-Redis stand-in (one node): 20 purchases a second, 80% credits, sent the way "
          f"the mobile app sends them (retried a second later with the same X-Request-Id, up to 3 attempts; 5 s per "
          f"attempt). 15 s in, the node restarts for maintenance and stays down {a.down:g} s; then 25 s more. Then 15 s "
          "against a plain redis-server.", "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
