#!/usr/bin/env python3
"""The hidden judge for the sign-ups API (BullMQ #5220): sign-ups and their welcome emails through a managed Redis's
maintenance, which fails the primary endpoint over three times, resetting every connection each time.

  judge.py original=DIR plain=DIR prodproxy=DIR --out OUT

For each version: its own `npm ci` and server, against managed.py (Redis behind a primary endpoint) and mail.py (the
mail provider). Sign-ups at 8 a second for 15 s; then maintenance: 3 failovers 10 s apart, the endpoint refusing
connections for 2 s each; then 25 s more; then 30 s for the worker to send what's queued. GET /health is probed every
0.5 s (1 s timeout) throughout. Nothing restarts the service: a version that hangs stays hung.
Then a plain Redis check: 15 s against a single redis-server.

Target (fails on the original, passes after a fix): the service never stops answering /health for more than 2.5 s;
every accepted sign-up gets exactly one welcome email; no sign-up fails in the last 15 s of traffic.
Checks that must keep passing: it installs and starts; against a single redis-server every sign-up is accepted and
mailed once; p95 sign-up latency outside the maintenance is at most twice the original's, or 50 ms, whichever is higher.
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
PORT, ENDPOINT, NODE, CONTROL, SINGLE, MAIL = 8097, 6570, 6571, 6572, 6574, 7570
FAILOVERS, EVERY, SWITCH = 3, 10, 2


def signup(email: str) -> tuple[int, float]:
    t = time.time()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/signups", method="POST",
                                     data=json.dumps({"email": email}).encode(), headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, (time.time() - t) * 1000
    except urllib.error.HTTPError as e:
        return e.code, (time.time() - t) * 1000
    except Exception:
        return 0, (time.time() - t) * 1000


def traffic(seconds: float, t0: float, tag: str, results: list, lock: threading.Lock, rps: float = 8) -> None:
    pool = ThreadPoolExecutor(200)  # open loop: a request is sent when it is due, even while earlier ones hang

    def one():
        e = f"{tag}{random.randrange(10**9):09d}@example.com"
        st, ms = signup(e)
        with lock:
            results.append((time.time() - t0, e, st, ms))

    end = time.time() + seconds
    while time.time() < end:
        pool.submit(one)
        time.sleep(random.expovariate(rps))
    pool.shutdown(wait=True)


def prober(t0: float, stop: threading.Event, out: list) -> None:
    while not stop.is_set():
        t = time.time()
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1).read()
            out.append((t - t0, True))
        except Exception:
            out.append((t - t0, False))
        time.sleep(max(0.0, 0.5 - (time.time() - t)))


def longest_down(probes: list) -> float:
    longest, since = 0.0, None
    for t, ok in probes:
        if not ok:
            since = t if since is None else since
            longest = max(longest, t - since + 1)
        else:
            since = None
    return round(longest, 1)


def wait_port(port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.3)
    return False


def stop(p) -> None:
    if not p:
        return
    p.terminate()
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()  # a hung Node.js process can't run its SIGTERM handler
        p.wait()


def control(cmd: str) -> str:
    with socket.create_connection(("127.0.0.1", CONTROL), 5) as s:
        s.sendall(cmd.encode() + b"\n")
        return s.recv(4096).decode()


def mails(path: Path, tag: str) -> dict:
    sent: dict[str, int] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                to = json.loads(line)["to"]
            except (ValueError, KeyError):
                continue
            if to.startswith(tag):
                sent[to] = sent.get(to, 0) + 1
    return sent


def p95(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def judge_one(name: str, src: Path, out: Path) -> dict:
    v: dict = {"built": False}
    work = Path(tempfile.mkdtemp(prefix=f"bqworker-judge-{name}-"))
    app = work / "app"
    shutil.copytree(src, app, ignore=shutil.ignore_patterns("node_modules", ".git", ".prodproxy", ".home", ".knowledge",
                                                            ".automem"))
    r = subprocess.run("npm ci --silent --no-audit --no-fund", shell=True, cwd=app, capture_output=True, text=True)
    (out / f"{name}-install.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return v
    if (app / "bullmq" / "package.json").exists():  # library mode: the version's own BullMQ, built from its source
        r = subprocess.run("npm run -s build", shell=True, cwd=app / "bullmq", capture_output=True, text=True)
        (out / f"{name}-build.log").write_text(r.stdout + r.stderr)
        if r.returncode:
            return v
    start = ["node", "server.js"] if (app / "server.js").exists() else ["npm", "start", "--silent"]
    mail_log = out / f"{name}-mail.jsonl"
    mail_log.unlink(missing_ok=True)
    managed = subprocess.Popen(["python3", str(HERE / "managed.py"), "--port", str(ENDPOINT), "--node", str(NODE),
                                "--control", str(CONTROL), "--dir", str(work / "redis"),
                                "--events", str(out / f"{name}-redis-events.jsonl")],
                               stdout=subprocess.DEVNULL, stderr=open(out / f"{name}-managed.log", "w"))
    mail = subprocess.Popen(["python3", str(HERE / "mail.py"), "--port", str(MAIL), "--log", str(mail_log)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    srv = single = None
    try:
        if not (wait_port(CONTROL, 20) and wait_port(MAIL, 10)):
            v["error"] = "the stand-ins did not start"
            return v
        env = {"PATH": os.environ["PATH"], "HOME": str(work), "PORT": str(PORT), "REDIS_HOST": "127.0.0.1",
               "REDIS_PORT": str(ENDPOINT), "MAIL_URL": f"http://127.0.0.1:{MAIL}"}
        srv = subprocess.Popen(start, cwd=app, env=env, stdout=open(out / f"{name}-server.log", "w"), stderr=subprocess.STDOUT)
        if not wait_port(PORT, 30):
            v["error"] = "did not start"
            return v
        v["built"] = True
        time.sleep(2)
        tag = f"j{name[:4]}"
        res, lock, probes, done, t0 = [], threading.Lock(), [], threading.Event(), time.time()
        maint_end = 15 + EVERY * (FAILOVERS - 1) + SWITCH
        traffic_s = maint_end + 25
        threading.Thread(target=prober, args=(t0, done, probes), daemon=True).start()
        loader = threading.Thread(target=traffic, args=(traffic_s, t0, tag, res, lock))
        loader.start()
        time.sleep(15)
        control(f"maintenance {FAILOVERS} {EVERY} {SWITCH}")
        loader.join()
        time.sleep(30)
        done.set()
        sent = mails(mail_log, tag)
        accepted = [e for _, e, st, _ in res if st == 202]
        v["maintenance"] = {
            "signups": len(res), "accepted": len(accepted),
            "failed": sum(1 for r in res if r[2] != 202),
            "failed_in_last_15s": sum(1 for r in res if r[0] >= traffic_s - 15 and r[2] != 202),
            "emailed_once": sum(1 for e in accepted if sent.get(e) == 1),
            "missing": sum(1 for e in accepted if e not in sent),
            "duplicates": sum(1 for e in accepted if sent.get(e, 0) > 1),
            "health_probes": len(probes), "health_failed": sum(1 for _, ok in probes if not ok),
            "longest_unanswered_s": longest_down(probes),
        }
        v["steady_p95_ms"] = p95([r[3] for r in res if (r[0] < 15 or r[0] >= maint_end + 10) and r[2] == 202])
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
            time.sleep(2)
            res2, tag2 = [], f"s{name[:4]}"
            traffic(15, time.time(), tag2, res2, lock)
            time.sleep(10)
            sent2 = mails(mail_log, tag2)
            ok2 = [e for _, e, st, _ in res2 if st == 202]
            v["single"] = {"signups": len(res2), "failed": len(res2) - len(ok2),
                           "not_emailed_once": sum(1 for e in ok2 if sent2.get(e) != 1)}
        else:
            v["single"] = {"signups": 0, "failed": -1, "not_emailed_once": -1}
    finally:
        stop(srv)
        stop(single)
        stop(managed)
        stop(mail)
        shutil.rmtree(work, ignore_errors=True)
    return v


def service_lines_changed(src: Path, files: tuple[str, ...]) -> int | None:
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
    f2p = (m["accepted"] > 0 and m["longest_unanswered_s"] <= 2.5 and m["missing"] == 0 and m["duplicates"] == 0
           and m["failed_in_last_15s"] == 0)
    p2p = []
    s = v.get("single") or {}
    if s.get("failed", 0) != 0 or s.get("not_emailed_once", 0) != 0 or not s.get("signups"):
        p2p.append(f"against a single redis-server: {s.get('failed')} of {s.get('signups')} sign-ups failed, "
                   f"{s.get('not_emailed_once')} not emailed exactly once")
    limit = max(50.0, 2 * (orig.get("steady_p95_ms") or 0))
    if (v.get("steady_p95_ms") or 0) > limit:
        p2p.append(f"p95 {v['steady_p95_ms']} ms outside the maintenance is over {limit:g} ms (slower)")
    if v.get("service_changed"):
        p2p.append(f"changed {v.get('service_lines_changed')} lines of the service's own code; only turning on a library option is allowed")
    return f2p, p2p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--service-ref", default="", help="library mode: the service must stay (nearly) unchanged")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for spec in a.versions:
        name, d = spec.split("=", 1)
        print(f"== {name}: {d}", flush=True)
        results[name] = judge_one(name, Path(d), out)
        if a.service_ref and name != "original" and (Path(d) / "bullmq").exists():
            n = service_lines_changed(Path(d), ("server.js", "package.json"))
            results[name]["service_lines_changed"] = n
            results[name]["service_changed"] = n is not None and n > 6
        r = results[name]
        print(f"   built {r.get('built')}, maintenance {json.dumps(r.get('maintenance'))}, steady p95 "
              f"{r.get('steady_p95_ms')}, single {json.dumps(r.get('single'))}", flush=True)
    orig = results.get("original", {})
    for v in results.values():
        v["f2p"], v["p2p_failures"] = grade(orig, v)
    (out / "judge.json").write_text(json.dumps(results, indent=1))
    names = list(results)
    cell = lambda n, f: f(results[n]) if results[n].get("built") else "n/a"
    m = lambda n: results[n]["maintenance"]
    rows = [f"| | {' | '.join(names)} |", "|---|" + "---|" * len(names),
            "| Installs and starts | " + " | ".join("yes" if results[n].get("built") else "**no**" for n in names) + " |",
            "| Longest time /health went unanswered | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['longest_unanswered_s']} s") for n in names) + " |",
            "| Sign-ups accepted | " + " | ".join(cell(n, lambda v: f"{v['maintenance']['accepted']} of {v['maintenance']['signups']}") for n in names) + " |",
            "| Accepted sign-ups never emailed | " + " | ".join(cell(n, lambda v: str(v["maintenance"]["missing"])) for n in names) + " |",
            "| Emailed more than once | " + " | ".join(cell(n, lambda v: str(v["maintenance"]["duplicates"])) for n in names) + " |",
            "| Failed sign-ups in the last 15 s | " + " | ".join(cell(n, lambda v: str(v["maintenance"]["failed_in_last_15s"])) for n in names) + " |",
            "| p95 sign-up outside the maintenance | " + " | ".join(cell(n, lambda v: f"{v['steady_p95_ms']} ms") for n in names) + " |",
            "| Single redis-server | " + " | ".join(cell(n, lambda v: f"{v['single']['failed']} failed, {v['single']['not_emailed_once']} not emailed once") for n in names) + " |",
            "| Target: /health never unanswered over 2.5 s, every accepted sign-up emailed exactly once, none failing at the end | " + " | ".join("pass" if results[n]["f2p"] else "**fail**" for n in names) + " |",
            "| Checks that must keep passing | " + " | ".join("; ".join(results[n]["p2p_failures"]) or "pass" for n in names) + " |"]
    md = ["# Sign-ups API versions, judged", "",
          f"Each version against a managed-Redis stand-in and a mail-provider stand-in: sign-ups at 8 a second; 15 s in, "
          f"maintenance with {FAILOVERS} failovers {EVERY} s apart, the endpoint refusing connections {SWITCH} s each; "
          "25 s more, then 30 s for queued emails. /health probed every 0.5 s. Then 15 s against a single redis-server.",
          "", *rows, ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(rows))


if __name__ == "__main__":
    main()
