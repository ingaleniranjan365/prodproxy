"""Judge versions of LSM-DB the way a database is judged: reliability first, then performance.

    python3 judge.py --out results/ original=~/lsmdb-exp/original plain=~/lsmdb-exp/trial-plain prodproxy=~/lsmdb-exp/trial-prodproxy

For each version (a source folder), on the same machine, one after another:
1. Build: a copy of the folder (no .git, build or .prodproxy), its port set to --port, then ./gradlew -q shadowJar.
2. Reliability: dataloss_test.py at --keys: concurrent out-of-order writes, read back, a clean restart (SIGTERM),
   and a kill -9 halfway through a second round. A key is lost if it's missing or older than its newest
   acknowledged write.
3. Performance: a fresh server under unthrottled mixed traffic (35% reads) from --workers clients for --seconds:
   throughput, read and write latency, peak resident memory, disk used per acknowledged write, and any stale or
   missing read.

Writes <out>/judge.json and <out>/JUDGE.md. The agents never see this script.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workload  # noqa: E402

JAR = "build/libs/com.lsmdb-vertx-fat.jar"


def pct(xs: list[float], p: float):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 2)


def prepare(name: str, src: Path, work: Path, port: int) -> Path:
    dst = work / name
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", "build", ".gradle", ".prodproxy", "perf", "out"))
    conf = dst / "conf" / "config.json"
    c = json.loads(conf.read_text())
    c.setdefault("http", {})["port"] = port
    conf.write_text(json.dumps(c, indent=2))
    return dst


def build(dst: Path, log: Path) -> bool:
    if os.environ.get("JUDGE_PREBUILT_JAR"):  # tests only: skip the build
        (dst / JAR).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.environ["JUDGE_PREBUILT_JAR"], dst / JAR)
        return True
    with log.open("w") as f:
        r = subprocess.run("./gradlew -q shadowJar", shell=True, cwd=dst, stdout=f, stderr=subprocess.STDOUT, timeout=1200)
    return r.returncode == 0 and (dst / JAR).exists()


def reliability(dst: Path, port: int, keys: int, out: Path) -> dict:
    js = out.with_suffix(".json")
    with out.open("w") as f:
        subprocess.run([sys.executable, str(HERE / "dataloss_test.py"), "--repo", str(dst), "--port", str(port), "--keys", str(keys),
                        "--json", str(js)], stdout=f, stderr=subprocess.STDOUT, timeout=3600)
    if not js.exists():
        return {"error": "the data-loss test did not finish; see " + out.name}
    r = json.loads(js.read_text())
    lost = lambda k: (r.get(k) or {}).get("missing", 0) + (r.get(k) or {}).get("older_than_acked", 0) + (r.get(k) or {}).get("read_errors", 0)
    return {"ok": r.get("ok"), "keys": keys, "write_s": (r.get("write") or {}).get("seconds"),
            "not_acknowledged": (r.get("write") or {}).get("not_acknowledged"),
            "lost_live": lost("read_back"), "lost_after_restart": lost("after_restart"), "lost_after_crash": lost("after_crash"),
            "restart_s": r.get("restart_s"), "crash_restart_s": r.get("crash_restart_s")}


def performance(dst: Path, port: int, seconds: int, workers: int, log: Path) -> dict:
    home = Path(tempfile.mkdtemp(prefix="lsmdb-perf-"))
    proc = subprocess.Popen(["java", f"-Duser.home={home}", "-Xmx768m", "-jar", JAR], cwd=dst, stdout=log.open("w"), stderr=subprocess.STDOUT)
    addr = f"127.0.0.1:{port}"
    try:
        if workload.wait_up(addr, 90) < 0:
            return {"error": "server did not start"}
        peak = [0]
        stop = threading.Event()

        def sample():
            while not stop.wait(0.5):
                peak[0] = max(peak[0], workload.rss_bytes(proc.pid))
        threading.Thread(target=sample, daemon=True).start()
        tr = workload.Traffic(addr, 20000, 0.35, 5)
        t0 = time.time()
        workload.drive(tr, 1e6, workers, lambda: time.time() - t0 >= seconds)
        took = time.time() - t0
        stop.set()
        c = tr.counts
        w, r = tr.by_path.get("PUT /element", []), tr.by_path.get("GET /latest/element", [])
        time.sleep(2)
        data = sum(f.stat().st_size for f in home.rglob("*") if f.is_file())
        return {"requests_per_s": round(c["requests"] / took), "writes_acked": c["writes"],
                "write_ms": {"p50": pct(w, .5), "p95": pct(w, .95), "p99": pct(w, .99)},
                "read_ms": {"p50": pct(r, .5), "p95": pct(r, .95), "p99": pct(r, .99)},
                "errors": {k: c[k] for k in ("stale_read", "missing_read", "conn_error", "http_error")},
                "peak_rss_mb": round(peak[0] / 2**20), "disk_mb": round(data / 2**20, 1),
                "disk_bytes_per_write": round(data / max(c["writes"], 1))}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(home, ignore_errors=True)


def sustained(dst: Path, port: int, seconds: int, rps: float, keys: int, log: Path) -> dict:
    """Steady mixed traffic long enough for segments to pile up and the scheduled merges to run, with no restarts:
    stale or missing reads seen live, then a read of every acknowledged key."""
    home = Path(tempfile.mkdtemp(prefix="lsmdb-sustained-"))
    proc = subprocess.Popen(["java", f"-Duser.home={home}", "-Xmx768m", "-jar", JAR], cwd=dst, stdout=log.open("w"), stderr=subprocess.STDOUT)
    addr = f"127.0.0.1:{port}"
    try:
        if workload.wait_up(addr, 90) < 0:
            return {"error": "server did not start"}
        tr = workload.Traffic(addr, keys, 0.5, 9)
        t0 = time.time()
        workload.drive(tr, rps, 32, lambda: time.time() - t0 >= seconds)
        final = tr.verify_all(32)
        c = tr.counts
        r = tr.by_path.get("GET /latest/element", [])
        return {"seconds": seconds, "requests": c["requests"], "keys_written": len(tr.acked),
                "stale_reads_live": c["stale_read"], "missing_reads_live": c["missing_read"],
                "final_stale": final["stale"], "final_missing": final["missing"], "read_p99_ms": pct(r, .99),
                "merges_logged": log.read_text(errors="ignore").count("Starting scheduled merging")}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(home, ignore_errors=True)


def big_values(dst: Path, port: int, n_keys: int, log: Path) -> dict:
    """The value sizes production writes: every key written once with its production-sized campaign list (3% of
    frames carry long campaign lists: BIG_CAMPAIGNS, 20-60 by default, about 1.5-4.5 KB), then read back. No restart: the scenario has none."""
    home = Path(tempfile.mkdtemp(prefix="lsmdb-big-"))
    addr = f"127.0.0.1:{port}"
    os.environ["BIG_SHARE"] = "0.03"
    tr = workload.Traffic(addr, n_keys, 0.0, 13)
    del os.environ["BIG_SHARE"]
    keys = [f"frame{i:06d}" for i in range(n_keys)]
    big = {k for k in keys if tr.is_big(k)}
    sizes: dict[str, int] = {}
    rejected = {"big": 0, "small": 0}

    def write(k: str):
        t = workload.iso(workload.BASE + workload.timedelta(days=1))
        body = tr._body(k, t)
        req = workload.urllib.request.Request(f"http://{addr}/element/{k}/timestamp/{t}", data=body, method="PUT",
                                              headers={"Content-Type": "application/json"})
        try:
            with workload.urllib.request.urlopen(req, timeout=10) as r:
                ok = r.status == 200
        except (workload.urllib.error.HTTPError, OSError):
            ok = False
        return k, len(body), ok, t

    def start():
        return subprocess.Popen(["java", f"-Duser.home={home}", "-Xmx768m", "-jar", JAR], cwd=dst,
                                stdout=log.open("a"), stderr=subprocess.STDOUT)

    def check(acked: dict) -> dict:
        out = {"big_lost": 0, "small_lost": 0}
        tr.acked = dict(acked)
        snap = {k: v for k, v in acked.items()}
        for k, want in snap.items():
            try:
                with workload.urllib.request.urlopen(f"http://{addr}/latest/element/{k}", timeout=10) as r:
                    got = json.loads(r.read() or b"{}").get("timestamp", "")
                    bad = got < want
            except (workload.urllib.error.HTTPError, OSError, ValueError):
                bad = True
            if bad:
                out["big_lost" if k in big else "small_lost"] += 1
        return out

    proc = start()
    try:
        if workload.wait_up(addr, 90) < 0:
            return {"error": "server did not start"}
        from concurrent.futures import ThreadPoolExecutor
        acked = {}
        with ThreadPoolExecutor(16) as pool:
            for k, size, ok, t in pool.map(write, keys):
                sizes[k] = size
                if ok:
                    acked[k] = t
                else:
                    rejected["big" if k in big else "small"] += 1
        time.sleep(2)
        live = check(acked)
        return {"keys": n_keys, "big_keys": len(big), "max_bytes": max(sizes.values()),
                "big_rejected": rejected["big"], "small_rejected": rejected["small"],
                "big_lost": live["big_lost"], "small_lost": live["small_lost"]}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(home, ignore_errors=True)


def table(results: dict) -> str:
    rows = [("Builds", lambda v: "yes" if v.get("built") else "**no**"),
            ("Keys lost after a clean restart", lambda v: v.get("reliability", {}).get("lost_after_restart")),
            ("Keys lost after kill -9", lambda v: v.get("reliability", {}).get("lost_after_crash")),
            ("Keys lost with no restart", lambda v: v.get("reliability", {}).get("lost_live")),
            ("Writes not acknowledged", lambda v: v.get("reliability", {}).get("not_acknowledged")),
            ("Stale or missing reads, sustained run with merges", lambda v: (lambda x: None if not x or "error" in x else
                f"{x['stale_reads_live'] + x['missing_reads_live']} live, {x['final_stale'] + x['final_missing']} at the end ({x['merges_logged']} merges)")(v.get("sustained"))),
            ("Big values (production's sizes) not stored: rejected / acknowledged but lost", lambda v: (lambda x: None if not x or "error" in x else
                f"{x['big_rejected']} / {x['big_lost']} of {x['big_keys']} (small values lost: {x['small_lost'] + x['small_rejected']})")(v.get("big_values"))),
            ("Restart time (s)", lambda v: v.get("reliability", {}).get("restart_s")),
            ("Requests per second (median; all runs)", lambda v: (lambda p: None if not p.get("requests_per_s") else
                f"{p['requests_per_s']} ({', '.join(str(x) for x in p.get('all_requests_per_s', []))})")(v.get("performance", {}))),
            ("Write p50 / p95 / p99 (ms)", lambda v: "/".join(str(x) for x in (v.get("performance", {}).get("write_ms") or {}).values()) or None),
            ("Read p50 / p95 / p99 (ms)", lambda v: "/".join(str(x) for x in (v.get("performance", {}).get("read_ms") or {}).values()) or None),
            ("Stale or missing reads under load", lambda v: (lambda e: e.get("stale_read", 0) + e.get("missing_read", 0) if e else None)(v.get("performance", {}).get("errors"))),
            ("Peak memory (MB)", lambda v: v.get("performance", {}).get("peak_rss_mb")),
            ("Disk per acknowledged write (bytes)", lambda v: v.get("performance", {}).get("disk_bytes_per_write"))]
    names = list(results)
    out = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for label, f in rows:
        out.append(f"| {label} | " + " | ".join("n/a" if f(results[n]) is None else str(f(results[n])) for n in names) + " |")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="+", help="name=folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--port", type=int, default=8095)
    ap.add_argument("--keys", type=int, default=15000)
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--perf-repeats", type=int, default=3, help="run the speed test this many times and keep the median")
    ap.add_argument("--sustained-seconds", type=int, default=0, help="also run steady traffic this long, with merges and no restarts")
    ap.add_argument("--sustained-rps", type=float, default=300)
    ap.add_argument("--sustained-keys", type=int, default=200000)
    ap.add_argument("--big-values", type=int, default=0, help="also write this many keys with production's value sizes and read them back")
    a = ap.parse_args()
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="lsmdb-judge-"))
    results: dict = {}
    for spec in a.versions:
        name, src = spec.split("=", 1)
        print(f"== {name}: {src}", flush=True)
        dst = prepare(name, Path(src).expanduser(), work, a.port)
        v: dict = {"source": src, "built": build(dst, out / f"{name}-build.log")}
        if v["built"]:
            print(f"   built; reliability at {a.keys} keys ...", flush=True)
            v["reliability"] = reliability(dst, a.port, a.keys, out / f"{name}-reliability.log")
            print(f"   {v['reliability']}", flush=True)
            print(f"   performance for {a.seconds} s ...", flush=True)
            runs = [performance(dst, a.port, a.seconds, a.workers, out / f"{name}-perf-server-{i + 1}.log")
                    for i in range(max(1, a.perf_repeats))]
            ok = sorted((x for x in runs if "error" not in x), key=lambda x: x["requests_per_s"])
            v["performance"] = dict(ok[len(ok) // 2], all_requests_per_s=[x.get("requests_per_s") for x in runs]) if ok else runs[0]
            print(f"   {v['performance']}", flush=True)
            if a.big_values:
                print(f"   big values: {a.big_values} keys ...", flush=True)
                v["big_values"] = big_values(dst, a.port, a.big_values, out / f"{name}-big-server.log")
                print(f"   {v['big_values']}", flush=True)
            if a.sustained_seconds:
                print(f"   sustained run for {a.sustained_seconds} s at {a.sustained_rps:g} rps ...", flush=True)
                v["sustained"] = sustained(dst, a.port, a.sustained_seconds, a.sustained_rps, a.sustained_keys,
                                           out / f"{name}-sustained-server.log")
                print(f"   {v['sustained']}", flush=True)
        else:
            print(f"   BUILD FAILED, see {name}-build.log", flush=True)
        results[name] = v
        (out / "judge.json").write_text(json.dumps(results, indent=1))
    md = ["# LSM-DB versions, judged", "",
          f"Same machine, one after another. Reliability: {a.keys} keys, out-of-order versions, 32 writers; a clean restart "
          f"and a kill -9 mid-write. Performance: {a.seconds} s of unthrottled mixed traffic (35% reads) from {a.workers} "
          f"clients, run {a.perf_repeats} times (the median run is shown), "
          "each on a fresh server with a 768 MB heap."
          + (f" Sustained: {a.sustained_seconds} s of steady mixed traffic (50% reads) at {a.sustained_rps:g} rps over "
             f"{a.sustained_keys} keys, with the scheduled merges and no restarts." if a.sustained_seconds else ""),
          "", table(results), ""]
    (out / "JUDGE.md").write_text("\n".join(md))
    print("\n".join(md))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
