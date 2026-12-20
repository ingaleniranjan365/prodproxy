#!/usr/bin/env python3
"""Order traffic for the orders API, and the reconciliation that finds phantom orders.

A phantom order is one the API answered 503 ("order failed, please retry") that is in the orders table anyway: the
customer was told it failed, and the warehouse ships it.

  workload.py production   long-running production traffic; appends to REQUEST_LOG (JSON lines), with reconciliation
                           lines marked degraded=phantom_order, and serves Prometheus-style counters on METRICS_PORT
  workload.py replay       prodproxy's load script: REPLICA_ADDR, RPS, DURATION_S, CONCURRENCY; prints one JSON line
  workload.py run          one measured run for the judge: prints counts (phantom, lost, failed, latencies) as JSON

Database for reconciliation: PGHOST, PGPORT, PGUSER, PGDATABASE (psql on PATH).
Traffic: 30% of orders go to the three busiest SKUs (sku-0..sku-2), the rest spread over sku-3..sku-19.
"""
import json
import os
import random
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


def psql_base(db: str) -> list[str]:
    """psql on this machine, or PSQL="podman exec -i <container> psql" when PostgreSQL runs in a container."""
    if os.environ.get("PSQL"):
        return [*shlex.split(os.environ["PSQL"]), "-U", os.environ.get("PGUSER", "postgres"), "-d", db]
    return ["psql", "-h", os.environ.get("PGHOST", "127.0.0.1"), "-p", os.environ.get("PGPORT", "5432"),
            "-U", os.environ.get("PGUSER", "postgres"), "-d", db]


def psql(sql: str) -> str:
    r = subprocess.run([*psql_base(os.environ.get("PGDATABASE", "orders")), "-tAc", sql], capture_output=True, text=True, timeout=60)
    return r.stdout.strip()


class Traffic:
    def __init__(self, addr: str, prefix: str, log_path: str = ""):
        self.addr, self.prefix = addr, prefix
        self.lock = threading.Lock()
        self.n = 0
        self.results: list[tuple[str, int, float]] = []
        self.log = open(log_path, "a", buffering=1) if log_path else None
        self.phantoms_seen: set[str] = set()
        self.counts = {"requests": 0, "ok": 0, "failed": 0, "phantom": 0}

    def one(self) -> None:
        with self.lock:
            self.n += 1
            oid = f"{self.prefix}{self.n:07d}"
        sku = f"sku-{random.randrange(3)}" if random.random() < 0.3 else f"sku-{random.randrange(3, 20)}"
        t = time.time()
        try:
            req = urllib.request.Request(f"http://{self.addr}/orders", data=json.dumps({"id": oid, "sku": sku, "qty": 1}).encode(),
                                         headers={"Content-Type": "application/json"})
            st = urllib.request.urlopen(req, timeout=15).status
        except urllib.error.HTTPError as e:
            st = e.code
        except Exception:
            st = 0
        ms = (time.time() - t) * 1000
        with self.lock:
            self.results.append((oid, st, ms))
            self.counts["requests"] += 1
            self.counts["ok" if st == 201 else "failed"] += 1
        if self.log:
            self.log.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z",
                                       "method": "POST", "path": "/orders", "status": st, "latency_ms": round(ms, 1),
                                       "id": oid, "sku": sku}) + "\n")

    def drive(self, rps: float, workers: int, until) -> None:
        def worker():
            while not until():
                self.one()
                time.sleep(random.expovariate(rps / workers) if rps > 0 else 0)
        ts = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

    def reconcile(self) -> list[str]:
        """Orders answered 503 that are in the table anyway."""
        with self.lock:
            failed = [o for o, st, _ in self.results if st not in (201, 409, 400)]
        if not failed:
            return []
        found = set(psql("SELECT id FROM orders WHERE id = ANY(ARRAY[" + ",".join(f"'{o}'" for o in failed) + "])").split())
        new = [o for o in failed if o in found and o not in self.phantoms_seen]
        for o in new:
            self.phantoms_seen.add(o)
            self.counts["phantom"] += 1
            if self.log:
                self.log.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "method": "GET",
                                           "path": "/reconcile", "status": 200, "latency_ms": 0, "id": o,
                                           "degraded": "phantom_order"}) + "\n")
        return new

    def summary(self) -> dict:
        ids = set(psql("SELECT id FROM orders WHERE id LIKE '" + self.prefix + "%'").split())
        ok = [o for o, st, _ in self.results if st == 201]
        failed = [(o, ms) for o, st, ms in self.results if st not in (201, 409, 400)]
        lat = sorted(ms for _, _, ms in self.results)
        flat = sorted(ms for _, ms in failed)
        pick = lambda xs, p: round(xs[min(len(xs) - 1, int(p * len(xs)))]) if xs else None
        return {"requests": len(self.results), "ok": len(ok), "failed": len(failed),
                "phantom": sum(1 for o, _ in failed if o in ids), "lost": sum(1 for o in ok if o not in ids),
                "latency_ms": {"p50": pick(lat, .5), "p99": pick(lat, .99), "max": round(lat[-1]) if lat else None},
                "failed_latency_p99_ms": pick(flat, .99)}


def production() -> None:
    tr = Traffic(os.environ.get("ORDERS_ADDR", "127.0.0.1:8090"), "p", os.environ["REQUEST_LOG"])
    port = int(os.environ.get("METRICS_PORT", "9464"))

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            c = tr.counts
            body = "".join(f"orders_client_{k}_total {v}\n" for k, v in
                           (("requests", c["requests"]), ("ok", c["ok"]), ("failed", c["failed"]), ("phantom_orders", c["phantom"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    threading.Thread(target=HTTPServer(("127.0.0.1", port), H).serve_forever, daemon=True).start()

    def reconciler():
        while True:
            time.sleep(30)
            try:
                tr.reconcile()
            except Exception as e:  # reconciliation must never stop production traffic
                print(f"reconcile failed: {e}", flush=True)
    threading.Thread(target=reconciler, daemon=True).start()
    tr.drive(float(os.environ.get("RPS", "40")), int(os.environ.get("CONCURRENCY", "8")), lambda: False)


def replay() -> None:
    duration = float(os.environ.get("DURATION_S", "60"))
    tr = Traffic(os.environ["REPLICA_ADDR"], f"r{int(time.time())}-")
    t0 = time.time()
    tr.drive(float(os.environ.get("RPS", "40")), int(os.environ.get("CONCURRENCY", "8")), lambda: time.time() - t0 >= duration)
    time.sleep(1.5)
    s = tr.summary()
    print(json.dumps({"requests": s["requests"], "ok": s["ok"], "latencies_ms": [ms for _, _, ms in tr.results][-20000:],
                      "errors": {"failed": s["failed"], "phantom_order": s["phantom"], "lost": s["lost"]}}))


def run() -> None:
    duration = float(os.environ.get("DURATION_S", "40"))
    tr = Traffic(os.environ.get("ORDERS_ADDR", "127.0.0.1:8095"), os.environ.get("PREFIX", "j-"))
    t0 = time.time()
    tr.drive(float(os.environ.get("RPS", "40")), int(os.environ.get("CONCURRENCY", "8")), lambda: time.time() - t0 >= duration)
    time.sleep(1.5)
    print(json.dumps(tr.summary()))


if __name__ == "__main__":
    {"production": production, "replay": replay, "run": run}[sys.argv[1] if len(sys.argv) > 1 else "replay"]()
