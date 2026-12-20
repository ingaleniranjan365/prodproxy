"""LSM-DB's production traffic, for the with/without-prodproxy experiment.

The use case: an ad bidder keeps, per screen ("frame"), the campaigns that may bid on it. A batch job writes each
frame's match list, versions arrive out of timestamp order, and the bidder reads the latest list for every bid
request. A read is wrong when it returns an older version than one the store already acknowledged ("stale") or
nothing at all ("missing").

Two modes:

    python3 workload.py production   # runs until stopped: steady traffic, rolling restarts, the odd kill -9;
                                     # writes the request log, and serves metrics
    python3 workload.py replay       # prodproxy's load script: REPLICA_ADDR, RPS, DURATION_S, CONCURRENCY from the
                                     # environment; restarts the replica mid-run; prints one JSON summary line

Settings come from environment variables (defaults in brackets):
  LSMDB_ADDR [127.0.0.1:8090]   server (production mode; replay uses REPLICA_ADDR)
  LSMDB_PIDFILE                  the supervisor's pidfile, to send the server SIGTERM / SIGKILL
  LSMDB_DATA                     the server's data folder (for disk metrics)
  KEYS [20000]  RPS [100]  READ_SHARE [0.35]  CONCURRENCY [16]
  BIG_SHARE [0]  share of frames whose campaign list is long (20-60 campaigns, about 1.5-4.5 KB instead of under 0.5 KB)
  BIG_CAMPAIGNS [20-60]  campaigns in a long list (320-900 makes frames of about 20-58 KB)
  production: REQUEST_LOG, EVENTS, METRICS_PORT [9464], RESTART_EVERY_S [300], KILL_EVERY_S [720], LOG_SAMPLE [20]
  replay: RESTARTS [rolling@0.45,kill@0.75] (fractions of DURATION_S)
"""
from __future__ import annotations

import http.server
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
ENV = os.environ.get


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Traffic:
    """Writes and reads with the bookkeeping to judge every read."""

    def __init__(self, addr: str, keys: int, read_share: float, seed: int):
        self.addr, self.keys, self.read_share = addr, keys, read_share
        self.rnd = random.Random(seed)
        self.lock = threading.Lock()
        self.acked: dict[str, str] = {}  # key -> newest timestamp the server acknowledged
        self.t0 = time.time()
        self.counts = {"requests": 0, "ok": 0, "stale_read": 0, "missing_read": 0, "conn_error": 0, "http_error": 0,
                       "writes": 0, "reads": 0}
        self.latencies: list[float] = []
        self.big_share = float(ENV("BIG_SHARE", "0"))
        lo, hi = ENV("BIG_CAMPAIGNS", "20-60").split("-")
        self.big_range = (int(lo), int(hi))
        self.by_path: dict[str, list[float]] = {}

    def _virtual_now(self) -> datetime:
        # a minute of match-list history per second of traffic, so timestamps keep moving forward
        return BASE + timedelta(seconds=(time.time() - self.t0) * 60 + 86400)

    def _key(self) -> str:
        with self.lock:
            return f"frame{self.rnd.randrange(self.keys):06d}"

    def _write_ts(self) -> str:
        with self.lock:
            lag = self.rnd.randrange(0, 3 * 3600)  # versions arrive up to three hours out of order
        return iso(self._virtual_now() - timedelta(seconds=lag))

    def is_big(self, key: str) -> bool:
        return (int(key[-6:]) * 7919) % 1000 < self.big_share * 1000

    def _body(self, key: str, t: str) -> bytes:
        with self.lock:
            n = self.rnd.randint(*self.big_range) if self.is_big(key) else self.rnd.randint(2, 6)
            camps = [{"campaign": f"c{self.rnd.randrange(5000):05d}", "format": self.rnd.choice(["video", "static"]),
                      "impressions": self.rnd.randrange(50, 5000)} for _ in range(n)]
        return json.dumps({"id": key, "timestamp": t, "campaigns": camps}).encode()

    def one(self) -> dict:
        key = self._key()
        with self.lock:
            is_read = self.rnd.random() < self.read_share and key in self.acked
        t0 = time.time()
        if is_read:
            with self.lock:
                want = self.acked.get(key, "")
            rec = {"path": "GET /latest/element", "key": key}
            try:
                with urllib.request.urlopen(f"http://{self.addr}/latest/element/{key}", timeout=10) as r:
                    got = json.loads(r.read() or b"{}").get("timestamp", "")
                    rec["status"] = r.status
                    rec["degraded"] = "stale_read" if got and got < want else ""
            except urllib.error.HTTPError as e:
                rec["status"] = e.code
                rec["degraded"] = "missing_read" if e.code == 404 and want else ""
            except (OSError, ValueError) as e:
                rec["status"], rec["degraded"] = 0, "conn_error"
        else:
            t = self._write_ts()
            body = self._body(key, t)
            rec = {"path": "PUT /element", "key": key, "bytes": len(body)}
            req = urllib.request.Request(f"http://{self.addr}/element/{key}/timestamp/{t}", data=body,
                                         method="PUT", headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    rec["status"], rec["degraded"] = r.status, ""
                    if r.status == 200:
                        with self.lock:
                            if t > self.acked.get(key, ""):
                                self.acked[key] = t
            except urllib.error.HTTPError as e:
                rec["status"], rec["degraded"] = e.code, ""
            except OSError:
                rec["status"], rec["degraded"] = 0, "conn_error"
        rec["total_ms"] = round((time.time() - t0) * 1000, 2)
        rec["ts"] = now_iso()
        with self.lock:
            c = self.counts
            c["requests"] += 1
            c["reads" if is_read else "writes"] += 1
            if rec["degraded"]:
                c[rec["degraded"]] += 1
            elif rec["status"] in (200, 404) or (200 <= rec["status"] < 300):
                c["ok"] += 1
            else:
                c["http_error"] += 1
            if rec["status"]:
                self.latencies.append(rec["total_ms"])
                bp = self.by_path.setdefault(rec["path"], [])
                if len(bp) < 500_000:
                    bp.append(rec["total_ms"])
                if len(self.latencies) > 200_000:
                    del self.latencies[:100_000]
        return rec

    def verify_all(self, workers: int) -> dict:
        """Read every acknowledged key once: how many come back stale or missing."""
        with self.lock:
            snap = dict(self.acked)
        res = {"checked": len(snap), "stale": 0, "missing": 0, "errors": 0}

        def check(item):
            key, want = item
            try:
                with urllib.request.urlopen(f"http://{self.addr}/latest/element/{key}", timeout=10) as r:
                    got = json.loads(r.read() or b"{}").get("timestamp", "")
                    return "stale" if got < want else "ok"
            except urllib.error.HTTPError as e:
                return "missing" if e.code == 404 else "errors"
            except (OSError, ValueError):
                return "errors"
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for r in pool.map(check, snap.items()):
                if r != "ok":
                    res[r] += 1
        return res


def server_pid(pidfile: str) -> int | None:
    try:
        return int(Path(pidfile).read_text().strip())
    except (OSError, ValueError):
        return None


def signal_server(pidfile: str, sig: int) -> int | None:
    pid = server_pid(pidfile)
    if pid:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return None
    return pid


def wait_up(addr: str, timeout_s: float = 120) -> float:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            urllib.request.urlopen(f"http://{addr}/latest/element/__probe__", timeout=1)
            return time.time() - t0
        except urllib.error.HTTPError:
            return time.time() - t0
        except OSError:
            time.sleep(0.2)
    return -1


def rss_bytes(pid: int | None) -> int:
    if not pid:
        return 0
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip()
        return int(out) * 1024 if out else 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def dir_bytes(path: str, sub: str = "") -> int:
    root = Path(path) / sub if path else None
    if not root or not root.exists():
        return 0
    if root.is_file():
        return root.stat().st_size
    return sum(f.stat().st_size for f in root.rglob("*") if f.is_file())


def drive(tr: Traffic, rps: float, workers: int, until, on_rec=None) -> None:
    """Send requests at about rps until until() is true."""
    gap = 1.0 / max(rps, 0.1)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        nxt = time.time()
        inflight = []
        while not until():
            nxt += gap
            fut = pool.submit(tr.one)
            if on_rec:
                fut.add_done_callback(lambda f: on_rec(f.result()) if not f.exception() else None)
            inflight.append(fut)
            if len(inflight) > workers * 4:
                inflight = [f for f in inflight if not f.done()]
                if len(inflight) > workers * 4:
                    inflight[0].result()
            delay = nxt - time.time()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1:
                nxt = time.time()


def production() -> None:
    addr = ENV("LSMDB_ADDR", "127.0.0.1:8090")
    pidfile, data = ENV("LSMDB_PIDFILE", ""), ENV("LSMDB_DATA", "")
    tr = Traffic(addr, int(ENV("KEYS", "20000")), float(ENV("READ_SHARE", "0.35")), int(ENV("SEED", "11")))
    reqlog = open(ENV("REQUEST_LOG", "requests.jsonl"), "a", buffering=1)
    events = open(ENV("EVENTS", "deploys.jsonl"), "a", buffering=1)
    sample = max(1, int(ENV("LOG_SAMPLE", "1")))
    restart_every, kill_every = float(ENV("RESTART_EVERY_S", "300")), float(ENV("KILL_EVERY_S", "720"))
    rps, workers = float(ENV("RPS", "100")), int(ENV("CONCURRENCY", "16"))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    restarts = {"rolling_deploy": 0, "oom_kill": 0}
    window: list[tuple[float, str, float]] = []  # (time, path, ms) over the last minute, for latency gauges
    lock = threading.Lock()
    n = [0]

    def on_rec(rec: dict) -> None:
        n[0] += 1
        if rec["degraded"] or rec["status"] not in (200, 404) or n[0] % sample == 0:
            reqlog.write(json.dumps({k: rec[k] for k in ("ts", "path", "status", "total_ms", "degraded") if k in rec}
                                    | {"id": rec["key"]} | ({"bytes": rec["bytes"]} if "bytes" in rec else {}) |
                                    ({"sampled_1_in": sample} if not rec["degraded"] else {})) + "\n")
        with lock:
            window.append((time.time(), rec["path"], rec["total_ms"]))

    def metrics() -> str:
        with lock:
            cut = time.time() - 60
            window[:] = [w for w in window if w[0] >= cut]
            lat = {p: sorted(ms for _, q, ms in window if q == p) for p in ("PUT /element", "GET /latest/element")}
        c = dict(tr.counts)
        pid = server_pid(pidfile)
        lines = [f'lsmdb_client_requests_total {c["requests"]}', f'lsmdb_client_writes_acknowledged_total {c["writes"]}',
                 f'lsmdb_client_stale_reads_total {c["stale_read"]}', f'lsmdb_client_missing_reads_total {c["missing_read"]}',
                 f'lsmdb_client_connection_errors_total {c["conn_error"]}', f'lsmdb_client_http_errors_total {c["http_error"]}',
                 f'lsmdb_process_resident_memory_bytes {rss_bytes(pid)}',
                 f'lsmdb_data_wal_bytes {dir_bytes(data, "wal")}', f'lsmdb_data_segments_bytes {dir_bytes(data, "segments")}',
                 f'lsmdb_data_total_bytes {dir_bytes(data)}', f'lsmdb_keys_written {len(tr.acked)}',
                 *[f'lsmdb_restarts_total{{reason="{k}"}} {v}' for k, v in restarts.items()]]
        for p, xs in lat.items():
            name = "write" if p.startswith("PUT") else "read"
            for q in (0.5, 0.95, 0.99):
                v = xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0
                lines.append(f'lsmdb_client_{name}_latency_ms{{quantile="{q}"}} {v}')
        return "\n".join(lines) + "\n"

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = metrics().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", int(ENV("METRICS_PORT", "9464"))), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def deploys():
        t0 = time.time()
        next_restart, next_kill = t0 + restart_every, t0 + kill_every
        while not stop.wait(1):
            t = time.time()
            if t >= next_kill:
                pid = signal_server(pidfile, signal.SIGKILL)
                restarts["oom_kill"] += 1
                events.write(json.dumps({"ts": now_iso(), "event": "oom_kill", "pid": pid}) + "\n")
                next_kill, next_restart = t + kill_every, max(next_restart, t + 60)
            elif t >= next_restart:
                pid = signal_server(pidfile, signal.SIGTERM)
                restarts["rolling_deploy"] += 1
                events.write(json.dumps({"ts": now_iso(), "event": "rolling_deploy", "pid": pid}) + "\n")
                next_restart = t + restart_every
    threading.Thread(target=deploys, daemon=True).start()
    print(f"production traffic to {addr} at {rps} rps; metrics on :{ENV('METRICS_PORT', '9464')}", flush=True)
    drive(tr, rps, workers, stop.is_set, on_rec)
    srv.shutdown()


def replay() -> None:
    addr = ENV("REPLICA_ADDR") or ENV("LSMDB_ADDR", "127.0.0.1:8081")
    duration, rps = float(ENV("DURATION_S", "60")), float(ENV("RPS", "100"))
    workers, pidfile = int(ENV("CONCURRENCY", "16")), ENV("LSMDB_PIDFILE", "")
    tr = Traffic(addr, int(ENV("KEYS", "20000")), float(ENV("READ_SHARE", "0.35")), int(ENV("SEED", "11")))
    plan = []
    for item in filter(None, ENV("RESTARTS", "rolling@0.45,kill@0.75").split(",")):
        kind, frac = item.split("@")
        plan.append((float(frac) * duration, kind))
    done_restarts = []
    t0 = time.time()

    def deploys():
        for at, kind in sorted(plan):
            while time.time() - t0 < at:
                time.sleep(0.2)
            if not pidfile:
                done_restarts.append({"kind": kind, "skipped": "no LSMDB_PIDFILE"})
                continue
            pid = signal_server(pidfile, signal.SIGKILL if kind == "kill" else signal.SIGTERM)
            time.sleep(1.5)
            up = wait_up(addr)
            done_restarts.append({"kind": kind, "at_s": round(time.time() - t0, 1), "pid": pid, "back_up_s": round(up, 1)})
    th = threading.Thread(target=deploys, daemon=True)
    th.start()
    drive(tr, rps, workers, lambda: time.time() - t0 >= duration)
    th.join(timeout=150)
    final = tr.verify_all(workers)
    c = tr.counts
    lat = tr.latencies[-20000:]
    print(json.dumps({"requests": c["requests"], "ok": c["ok"], "latencies_ms": lat,
                      "errors": {k: c[k] for k in ("stale_read", "missing_read", "conn_error", "http_error") if c[k]}
                      | {"final_check": final}, "restarts": done_restarts}))


if __name__ == "__main__":
    {"production": production, "replay": replay}[sys.argv[1] if len(sys.argv) > 1 else "replay"]()
