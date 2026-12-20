#!/usr/bin/env python3
"""Work through suite/queue.csv on this machine, one run at a time, and keep the tracker's rows.

  python3 suite/run.py status              the queue and where each item stands
  python3 suite/run.py start [N]           run the next N queued items in the background (default: all)
  python3 suite/run.py stop                stop the queue; the run in progress finishes (pkill -f examples/lsmdb/ stops it too)
  tail -f .prodproxy/suite/suite.log

State and results stay in .prodproxy/suite/ (untracked), so git pull keeps working while runs go on:
  state.json        status of each queue item
  runs.local.csv    one row per arm, in the same columns as suite/runs.csv
  memory/<item>/    project memory recorded by items with memory=seed
Two failed items in a row stop the queue (a usage limit or a broken machine should not burn the rest).
"""
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PP = Path(__file__).resolve().parent.parent
SUITE = Path(os.environ.get("SUITE_STATE_DIR") or PP / ".prodproxy" / "suite")
QUEUE = Path(os.environ.get("SUITE_QUEUE") or PP / "suite" / "queue.csv")
STATE = SUITE / "state.json"
LOCAL = SUITE / "runs.local.csv"
LOG = SUITE / "suite.log"
EXPS = Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "lsmdb-experiments")
EXPERIMENT = os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/lsmdb/experiment.sh")
# runner -> (experiment script, its runs folder, the verdict's scenario name for a queue scenario)
RUNNERS = {
    "lsmdb": (EXPERIMENT, EXPS, lambda sc: sc),
    "pgorders": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/pgorders/experiment.sh"),
                 Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "pgorders-experiments"),
                 lambda sc: f"pgorders-{sc}"),
    "pgidle": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/pgidle/experiment.sh"),
               Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "pgidle-experiments"),
               lambda sc: f"pgidle-{sc}"),
}
sys.path.insert(0, str(PP / "suite"))
import verdict  # noqa: E402

FIELDS = list(csv.DictReader((PP / "suite" / "runs.csv").open()).fieldnames)


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def queue() -> list[dict]:
    return list(csv.DictReader(QUEUE.open()))


def state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(st: dict) -> None:
    SUITE.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))


def busy() -> bool:
    r = subprocess.run(["pgrep", "-f", "examples/(lsmdb|pgorders|pgidle)/(batch|experiment).sh --foreground"], capture_output=True)
    return r.returncode == 0


def recorded(scenario: str, exps: Path = EXPS, tag: str = "") -> Path | None:
    """The newest recorded production for a scenario, from any earlier run on this machine."""
    for d in sorted(exps.glob(f"*-{scenario}"), reverse=True):
        p = d / "production"
        if (p / "scenario").exists() and (p / "scenario").read_text().strip() == (tag or scenario) and (p / "requests.jsonl").exists():
            return d
    return None


def memory_dir(spec: str, st: dict) -> Path | None:
    """from:<item>: the memory that item recorded (seed) or ended with (its memory arm's copy)."""
    qid = spec.split(":", 1)[1]
    seed = SUITE / "memory" / qid
    if (seed / "lsmdb" / "fixes").exists():
        return seed
    run = st.get(qid, {}).get("run_dir")
    for arm in ("memory", "prodproxy"):
        p = Path(run or "/nonexistent") / arm / "knowledge"
        if (p / "lsmdb" / "fixes").exists():
            return p
    return None


def session_result(path: Path) -> dict:
    res = {}
    if path.exists():
        for line in path.read_text(errors="ignore").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "result":
                res = e
    return res


def reproduced(context: Path) -> str:
    """From prodproxy's CONTEXT.md replays table: did the 'before' replay show more errors than 'after'?"""
    if not context.exists():
        return "no CONTEXT.md"
    rows = {}
    for line in context.read_text(errors="ignore").splitlines():
        m = re.match(r"\|\s*([\w.-]+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|", line)
        if m:
            rows[m.group(1)] = float(m.group(4))
    before = next((v for k, v in rows.items() if k.startswith("before")), None)
    after = next((v for k, v in rows.items() if k.startswith("after")), None)
    if before is None:
        return "no before replay"
    if after is None:
        return f"before replay only (error rate {before:.1%})"
    return f"{'yes' if before > after else 'no'} (before replay error rate {before:.1%}, after {after:.1%})"


def rows_for(item: dict, run: Path) -> list[dict]:
    v = verdict.verdicts(run, RUNNERS[item.get("runner", "lsmdb")][2](item["scenario"]))
    judged = json.loads((run / "judge" / "judge.json").read_text())
    orig_rps = verdict._rps(judged.get("original", {})) if "performance" in judged.get("original", {}) else None
    out = []
    for arm in item["arms"].split():
        res = session_result(run / arm / "session.jsonl")
        secs = int((run / arm / "seconds").read_text()) if (run / arm / "seconds").exists() else 0
        x = v.get(arm, {})
        audit = "see RESULTS.md"
        out.append({
            "run_id": f"{run.name}", "case_id": item["case_id"], "arm": arm, "date": run.name[:4] + "-" + run.name[4:6] + "-" + run.name[6:8],
            "minutes": secs // 60, "cost_usd": "" if res.get("total_cost_usd") is None else round(res["total_cost_usd"], 2),
            "blind_audit": audit, "f2p": "pass" if x.get("f2p") else "fail", "p2p_failures": "; ".join(x.get("p2p_failures", [])),
            "reproduced": "n/a (plain)" if arm == "plain" else reproduced(run / arm / "CONTEXT.md"),
            "claim": x.get("claim", ""), "verdict": x.get("verdict", "no verdict"),
            "requests_per_s": (verdict._rps(judged.get(arm, {})) if orig_rps else "") or "", "original_requests_per_s": orig_rps or "",
            "result_dir": f"{item['queue_id']}: {run}"})
    return out


def append(rows: list[dict]) -> None:
    new = not LOCAL.exists()
    with LOCAL.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def run_item(item: dict, st: dict) -> bool:
    qid = item["queue_id"]
    if item["runner"] not in RUNNERS:
        log(f"{qid}: runner {item['runner']} is not automated yet; skipped")
        st[qid] = {"status": "skipped", "why": f"runner {item['runner']}"}
        return True
    experiment, exps, vscen = RUNNERS[item["runner"]]
    env = dict(os.environ, SCENARIO=item["scenario"], ARMS=item["arms"])
    rec = recorded(item["scenario"], exps, vscen(item["scenario"])) if item["signals_from"] == "reuse" else None
    if rec:
        env["SIGNALS_FROM"] = str(rec)
    mem = item["memory"]
    if mem == "seed":
        seed = SUITE / "memory" / qid
        shutil.rmtree(seed, ignore_errors=True)
        seed.mkdir(parents=True)
        env["TRIAL_KNOWLEDGE_DIR"] = str(seed)
    elif mem.startswith("from:"):
        md = memory_dir(mem, st)
        if not md:
            log(f"{qid}: no memory recorded by {mem[5:]} yet; skipped (run that item first)")
            st[qid] = {"status": "blocked", "why": f"needs memory from {mem[5:]}"}
            return True
        env["MEMORY_FROM"] = str(md)
    run = exps / f"{datetime.now():%Y%m%d-%H%M}-{item['scenario']}"
    n = 2
    while run.exists():
        run, n = exps / f"{datetime.now():%Y%m%d-%H%M}-{n}-{item['scenario']}", n + 1
    run.mkdir(parents=True)
    (exps / "latest").unlink(missing_ok=True)
    (exps / "latest").symlink_to(run)
    env["RUN"] = str(run)
    st[qid] = {"status": "running", "run_dir": str(run), "started": datetime.now().isoformat(timespec="seconds"),
               "production": f"recorded from {rec.name}" if rec else "live"}
    save(st)
    log(f"{qid}: {item['case_id']} ({item['arms']}), production {st[qid]['production']}, memory {mem or 'off'} -> {run}")
    with (run / "run.log").open("w") as out:
        rc = subprocess.run(["bash", experiment, "--foreground"], env=env,
                            stdout=out, stderr=subprocess.STDOUT).returncode
    st[qid]["finished"] = datetime.now().isoformat(timespec="seconds")
    if rc != 0 or not (run / "judge" / "judge.json").exists():
        tail = (run / "run.log").read_text(errors="ignore").splitlines()[-3:]
        st[qid].update(status="failed", why=" | ".join(tail))
        save(st)
        log(f"{qid}: FAILED: {' | '.join(tail)}")
        return False
    try:
        rows = rows_for(item, run)
    except Exception as e:  # a judge or verdict gap should not lose the run
        st[qid].update(status="judged, no verdict", why=f"{type(e).__name__}: {e}")
        save(st)
        log(f"{qid}: judged, but no verdict: {e}")
        return True
    append(rows)
    st[qid].update(status="done", verdicts={r["arm"]: r["verdict"] for r in rows})
    save(st)
    log(f"{qid}: done: " + ", ".join(f"{r['arm']} {r['verdict']} ({r['minutes']} min, ${r['cost_usd']})" for r in rows))
    return True


def adopt(st: dict) -> None:
    """Finish items a stopped runner left as running: their experiment ran on without it."""
    items = {it["queue_id"]: it for it in queue()}
    for qid, s in st.items():
        if s.get("status") != "running" or qid not in items:
            continue
        run = Path(s.get("run_dir", ""))
        if not (run / "judge" / "judge.json").exists():
            s.update(status="failed", why="the runner was restarted and this run never reached the judge")
            log(f"{qid}: left unfinished by an earlier runner; marked failed")
            continue
        try:
            rows = rows_for(items[qid], run)
        except Exception as e:
            s.update(status="judged, no verdict", why=f"{type(e).__name__}: {e}")
            continue
        append(rows)
        s.update(status="done", verdicts={r["arm"]: r["verdict"] for r in rows})
        log(f"{qid}: finished by this runner: " + ", ".join(f"{r['arm']} {r['verdict']}" for r in rows))
    save(st)


def work(n: int) -> None:
    st = state()
    done_now, fails, tried = 0, 0, set()
    while done_now < n:
        while busy():
            log("another experiment is running; waiting for it to finish")
            time.sleep(300)
        adopt(st)
        # read the queue again every time, so items added while the runner works are picked up
        item = next((it for it in queue() if it["queue_id"] not in tried and st.get(it["queue_id"], {}).get("status")
                     not in ("done", "running", "judged, no verdict", "skipped")), None)
        if item is None:
            break
        tried.add(item["queue_id"])
        ok = run_item(item, st)
        save(st)
        done_now += 1
        fails = 0 if ok else fails + 1
        if fails >= 2:
            log("two failed items in a row: stopping the queue. See the run logs above.")
            break
        time.sleep(20)
    log(f"queue: stopped after {done_now} item(s)")


def status() -> None:
    st = state()
    items = queue()
    print(f"{'item':6} {'case':22} {'arms':18} {'status':10} details")
    for it in items:
        s = st.get(it["queue_id"], {})
        det = s.get("verdicts") or s.get("why") or s.get("run_dir") or it["purpose"]
        print(f"{it['queue_id']:6} {it['case_id']:22} {it['arms']:18} {s.get('status', 'queued'):10} {det}")
    if LOCAL.exists():
        print()
        verdict.score_tracker(LOCAL)


def start(n: int) -> None:
    if busy():
        print("an LSM-DB experiment is running now; the queue will wait for it to finish, then start.")
    SUITE.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve()), "_work", str(n)]
    if shutil.which("caffeinate"):
        cmd = ["caffeinate", "-i", "-s", *cmd]
    with LOG.open("a") as out:
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(60)  # the first item's checks fail fast: show them now
    print(LOG.read_text(errors="ignore")[-1500:])
    for run in sorted([*EXPS.glob("2*"), *RUNNERS["pgorders"][1].glob("2*"), *RUNNERS["pgidle"][1].glob("2*")], key=lambda p: p.name)[-1:]:
        if (run / "run.log").exists():
            print("".join((run / "run.log").read_text(errors="ignore").splitlines(True)[-6:]))
    if p.poll() is not None:
        print("the queue stopped (see above)")
        sys.exit(1)
    print(f"queue running (pid {p.pid}). Progress: tail -f {LOG}   Status: python3 suite/run.py status")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        status()
    elif cmd == "start":
        start(int(sys.argv[2]) if len(sys.argv) > 2 else 10_000)
    elif cmd == "_work":
        work(int(sys.argv[2]))
    elif cmd == "stop":
        subprocess.run(["pkill", "-f", "suite/run.py _work"])
        print("queue stopped; a run in progress keeps going (pkill -f examples/lsmdb/ stops it too)")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
