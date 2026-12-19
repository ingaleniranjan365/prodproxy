"""Data-loss test for the Vert.x LSM-DB.

Writes many versions of many keys concurrently, out of timestamp order, then checks that every key returns the value
with the newest timestamp it acknowledged. Then checks the same after a clean restart and after a crash (kill -9 in
the middle of writing). Uses only the Python standard library.

    ./gradlew shadowJar
    python3 perf/dataloss_test.py                    # defaults: 5000 keys, 1-20 versions each, 32 writers
    python3 dataloss_test.py --repo ~/code/lsmdb     # from anywhere else, e.g. prodproxy's examples/lsmdb

Each run uses its own data folder (the server's user.home), so it never touches ~/data.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_TS = datetime(2016, 1, 1, tzinfo=timezone.utc)


def ts(seconds: int) -> str:
    return (BASE_TS + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def payload(key: str, t: str, version: int) -> bytes:
    """A body shaped like the README's taxi-trip example: the id and timestamp the server's recovery reads back."""
    return json.dumps({"vendor_id": 1, "passenger_count": 1 + version % 4, "pickup_longitude": -74.00548553466797,
                       "pickup_latitude": 40.72861862182617, "id": key, "store_and_fwd_flag": "N",
                       "trip_duration": str(100 + version), "dropoff_longitude": -73.9604045545196,
                       "dropoff_latitude": 40.76793310379328, "timestamp": t, "version": version}).encode()


class Server:
    def __init__(self, jar: Path, home: Path, port: int, log: Path, root: Path):
        self.jar, self.home, self.port, self.log, self.root, self.proc = jar, home, port, log, root, None

    def start(self) -> float:
        t0 = time.time()
        self.proc = subprocess.Popen(["java", f"-Duser.home={self.home}", "-Xmx768m", "-jar", str(self.jar)],
                                     cwd=self.root, stdout=open(self.log, "a"), stderr=subprocess.STDOUT)
        for _ in range(240):
            if self.proc.poll() is not None:
                sys.exit(f"server exited on start (code {self.proc.returncode}); see {self.log}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/latest/element/__probe__", timeout=1)
                return time.time() - t0
            except urllib.error.HTTPError:
                return time.time() - t0  # 404 for an unknown key means it is serving
            except OSError:
                time.sleep(0.25)
        sys.exit(f"server did not start in 60 s; see {self.log}")

    def stop(self, crash: bool = False) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGKILL if crash else signal.SIGTERM)
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                print("  server did not stop within 60 s of SIGTERM; killing it")
                self.proc.kill()
                self.proc.wait(timeout=30)


def put(port: int, key: str, t: str, body: bytes) -> tuple[bool, str]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/element/{key}/timestamp/{t}", data=body, method="PUT",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200, str(r.status)
    except urllib.error.HTTPError as e:
        return False, f"{e.code}"
    except OSError as e:
        return False, type(e).__name__


def get(port: int, key: str) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/latest/element/{key}", timeout=30) as r:
            text = r.read().decode()
            return json.loads(text) if text and text != "{}" else None
    except urllib.error.HTTPError:
        return None
    except (OSError, ValueError):
        return {"__error__": True}


def workload(keys: int, max_versions: int, seed: int) -> list[tuple[str, str, int]]:
    rnd = random.Random(seed)
    writes = []
    for k in range(keys):
        key = f"id{k:07d}"
        n = rnd.randint(1, max_versions)
        for v, s in enumerate(sorted(rnd.sample(range(1, 10_000_000), n))):
            writes.append((key, ts(s), v))
    rnd.shuffle(writes)  # out of timestamp order, like the README's workload
    return writes


def write_all(port: int, writes, workers: int, state: dict | None = None) -> dict:
    """Sends writes concurrently. Returns, per key, the newest timestamp the server acknowledged, plus counts.
    Progress is visible in `state` while it runs (the crash step watches it)."""
    state = state if state is not None else {}
    acked: dict[str, str] = state.setdefault("acked", {})
    sent: dict[str, str] = state.setdefault("sent", {})
    failures: dict[str, int] = state.setdefault("failures", {})
    lock = threading.Lock()
    done = state.setdefault("done", [0])

    def one(w):
        key, t, v = w
        with lock:
            if t > sent.get(key, ""):
                sent[key] = t
        ok, why = put(port, key, t, payload(key, t, v))
        with lock:
            done[0] += 1
            if ok:
                if t > acked.get(key, ""):
                    acked[key] = t
            else:
                failures[why] = failures.get(why, 0) + 1

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for w in writes:
            pool.submit(one, w)
    return {"acked": acked, "sent": sent, "failures": failures, "seconds": round(time.time() - t0, 1), "count": done[0]}


def verify(port: int, expected: dict[str, str], sent: dict[str, str], workers: int) -> dict:
    """A key is lost if it is missing or returns a value older than its newest acknowledged write."""
    lost, stale, newer_unacked, errors = [], [], 0, 0

    def one(key):
        return key, get(port, key)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for key, got in pool.map(one, expected):
            want = expected[key]
            if got is None:
                lost.append(key)
            elif got.get("__error__"):
                errors += 1
            elif got.get("timestamp", "") < want:
                stale.append((key, want, got.get("timestamp")))
            elif got.get("timestamp", "") > want:
                newer_unacked += 1  # a write still in flight when the server went down; fine
    return {"keys": len(expected), "missing": len(lost), "older_than_acked": len(stale), "read_errors": errors,
            "newer_than_acked": newer_unacked, "examples_missing": lost[:5], "examples_older": stale[:5]}


def report(name: str, r: dict) -> bool:
    bad = r["missing"] + r["older_than_acked"] + r["read_errors"]
    print(f"  {name}: {r['keys']} keys checked, {r['missing']} missing, {r['older_than_acked']} older than acknowledged"
          f", {r['read_errors']} read errors" + (f", {r['newer_than_acked']} newer (in-flight)" if r["newer_than_acked"] else "")
          + ("  -> DATA LOSS" if bad else "  -> ok"))
    if r["examples_missing"]:
        print(f"    missing, e.g. {r['examples_missing']}")
    if r["examples_older"]:
        print(f"    older, e.g. (key, acked, returned) {r['examples_older'][:3]}")
    return bad == 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(ROOT), help="the LSM-DB checkout (the server reads conf/ from it)")
    ap.add_argument("--jar", default="", help="default: <repo>/build/libs/com.lsmdb-vertx-fat.jar")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--keys", type=int, default=5000)
    ap.add_argument("--max-versions", type=int, default=20)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--keep", action="store_true", help="keep the data folder afterwards")
    ap.add_argument("--json", default="", help="also write the results to this JSON file")
    a = ap.parse_args()
    root = Path(a.repo).expanduser().resolve()
    jar = Path(a.jar).expanduser() if a.jar else root / "build/libs/com.lsmdb-vertx-fat.jar"
    if not jar.exists():
        sys.exit(f"{jar} not found; build it first: ./gradlew shadowJar")
    home = Path(tempfile.mkdtemp(prefix="lsmdb-dataloss-"))
    log = home / "server.log"
    srv = Server(jar, home, a.port, log, root)
    print(f"data folder: {home}\nserver log: {log}")
    ok = True
    res: dict = {}
    try:
        # 1. Concurrent, out-of-order writes, then read everything back
        res["start_s"] = round(srv.start(), 2)
        print(f"started in {res['start_s']:.1f} s")
        writes = workload(a.keys, a.max_versions, a.seed)
        print(f"1. writing {len(writes)} versions of {a.keys} keys with {a.workers} writers ...")
        w = write_all(a.port, writes, a.workers)
        print(f"   {w['count']} writes in {w['seconds']} s, {sum(w['failures'].values())} not acknowledged {w['failures'] or ''}")
        res["write"] = {k: w[k] for k in ("count", "seconds")} | {"not_acknowledged": sum(w["failures"].values())}
        res["read_back"] = verify(a.port, w["acked"], w["sent"], a.workers)
        ok &= report("read back", res["read_back"])

        # 2. Clean restart
        srv.stop()
        res["restart_s"] = round(srv.start(), 2)
        print(f"2. clean restart (SIGTERM): started again in {res['restart_s']:.1f} s")
        res["after_restart"] = verify(a.port, w["acked"], w["sent"], a.workers)
        ok &= report("after restart", res["after_restart"])

        # 3. Crash in the middle of a second round of writes
        writes2 = workload(a.keys, a.max_versions, a.seed + 1)
        # newer than every first-round timestamp, so each acknowledged write in this round becomes the key's latest
        writes2 = [(k, (datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ") + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ"), v)
                   for k, t, v in writes2]
        expected = dict(w["acked"])
        crash_at = len(writes2) // 2
        print(f"3. crash: {len(writes2)} more writes; kill -9 once {crash_at} are done, with writes in flight ...")
        state: dict = {}
        writer = threading.Thread(target=write_all, args=(a.port, writes2, a.workers, state))
        writer.start()
        while writer.is_alive() and state.get("done", [0])[0] < crash_at:
            time.sleep(0.05)
        srv.stop(crash=True)
        writer.join()
        for k, t in state.get("acked", {}).items():
            if t > expected.get(k, ""):
                expected[k] = t
        acked_n = state["done"][0] - sum(state.get("failures", {}).values())
        print(f"   killed after {acked_n} acknowledged writes in this round")
        res["crash_restart_s"] = round(srv.start(), 2)
        print(f"   started again in {res['crash_restart_s']:.1f} s")
        res["after_crash"] = verify(a.port, expected, state.get("sent", {}), a.workers)
        ok &= report("after crash", res["after_crash"])
    finally:
        srv.stop()
        if not a.keep:
            if (root / "build").exists():
                shutil.copy(log, root / "build" / "dataloss-server.log")
            shutil.rmtree(home, ignore_errors=True)
    print("RESULT:", "no data loss found" if ok else "DATA LOSS FOUND")
    if a.json:
        Path(a.json).write_text(json.dumps({"ok": ok, **res}, indent=1, default=str))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
