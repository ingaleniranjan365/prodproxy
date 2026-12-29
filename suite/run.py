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
  seeds/<name>/     frozen starting memory for the plainmem and pmem arms (memory=record:<name> makes one)

Memory for the plainmem and pmem arms (Claude Code's auto memory, and prodproxy's project memory for pmem):
  empty             both start with no memory (the first task on a project)
  record:<name>     both start empty; what each holds at the end is frozen as seeds/<name> (read-only, with a manifest)
  seed:<name>       both start from a copy of seeds/<name>; the run counts only if what each arm started with
                    hashes the same as the seed, so every repeat starts from an identical state
  seed:<a>,record:<b>  start from seeds/<a> and freeze what each arm ends with as seeds/<b>: a chain of related
                    bugs, where the next bug starts from the memory left by this one. Repeats of this bug use
                    seed:<a> alone, so they start where this run started.
stage hold          leave this item in the queue but don't run it (set the stage back to 0 to run it)
stage if-disagree   run this item only if an earlier item of the same case, arms and memory gave some arm a different
                    verdict from another (the third run of a pair)
SUITE_AUTO_PULL=1   before each item, git pull --ff-only, so cases pushed while the queue works are picked up; and
                    with nothing to run, wait for new items instead of exiting
Failures            two failed items in a row pause the queue for 15 minutes, then it clears leftover processes and
                    tries again; an item that fails twice is set aside ("gave up"), so one broken case can't stop the
                    night. A file named PAUSE in the state folder holds the queue until it's removed.
Two failed items in a row stop the queue (a usage limit or a broken machine should not burn the rest).
"""
import csv
import hashlib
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
    "pgpooler": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/pgpooler/experiment.sh"),
                 Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "pgpooler-experiments"),
                 lambda sc: f"pgpooler-{sc}"),
    "rdfailover": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/rdfailover/experiment.sh"),
                   Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "rdfailover-experiments"),
                   lambda sc: f"rdfailover-{sc}"),
    "chscale": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/chscale/experiment.sh"),
                Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "chscale-experiments"),
                lambda sc: f"chscale-{sc}"),
    "pgfailover": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/pgfailover/experiment.sh"),
                   Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "pgfailover-experiments"),
                   lambda sc: f"pgfailover-{sc}"),
    "rdpoints": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/rdpoints/experiment.sh"),
                 Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "rdpoints-experiments"),
                 lambda sc: f"rdpoints-{sc}"),
    "bqworker": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "examples/bqworker/experiment.sh"),
                 Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "bqworker-experiments"),
                 lambda sc: f"bqworker-{sc}"),
    "swereb": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "suite/swerebench.sh"),
               Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "swereb-experiments"),
               lambda sc: f"swereb-{sc}"),
    # research experiments from other repositories (model-terrarium, queued as modeltrace.<experiment>...): no agents, no judge; done when RESULTS.md exists
    "research": (os.environ.get("SUITE_EXPERIMENT") or str(PP / "suite/research.sh"),
                 Path(os.environ.get("SUITE_EXPERIMENTS_DIR") or PP / ".prodproxy" / "research-runs"),
                 lambda sc: f"research-{sc}"),
}
# Programs a case needs on this machine beyond what every harness checks. An item whose runner lacks one waits (it
# isn't counted as a failure) and is tried again later, so installing the program is enough to let it run.
PREREQS = {"pgpooler": ["pgbouncer"], "rdfailover": ["redis-server"], "chscale": ["go", "clickhouse"],
           "pgfailover": ["initdb", "pg_ctl", "pg_basebackup", "postgres"], "bqworker": ["redis-server"], "rdpoints": ["redis-server"], "swereb": ["podman"],
           "research": ["uv", "git"]}
INSTALL = {"pgfailover": "brew install postgresql@17 && brew link --force postgresql@17"}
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
    r = subprocess.run(["pgrep", "-f", "(examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|rdpoints|chscale|pgfailover|bqworker)/(batch|experiment)|suite/swerebench|suite/research).sh --foreground"], capture_output=True)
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


MEM_ARMS = ("plainmem", "pmem")


def tree_hash(root: Path) -> str:
    """One hash over every file's relative path and bytes (an empty or missing folder hashes as 'empty')."""
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != ".DS_Store") if root.is_dir() else []
    if not files:
        return "empty"
    h = hashlib.sha256()
    for f in files:
        h.update(str(f.relative_to(root)).encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:16]


def seed_manifest(seed: Path) -> dict:
    return {arm: {part: tree_hash(seed / arm / part) for part in ("automem", "knowledge")} for arm in MEM_ARMS}


def freeze_seed(run: Path, name: str, arms: list[str]) -> dict:
    """What each memory arm of a record:<name> item holds at the end becomes seeds/<name>, read-only."""
    seed = SUITE / "seeds" / name
    if seed.exists():
        for p in seed.rglob("*"):
            p.chmod(0o755 if p.is_dir() else 0o644)
        shutil.rmtree(seed)
    for arm in MEM_ARMS:
        for part in ("automem", "knowledge"):
            src = run / arm / part
            (seed / arm / part).mkdir(parents=True, exist_ok=True)
            if arm in arms and src.is_dir():
                shutil.copytree(src, seed / arm / part, dirs_exist_ok=True)
    man = seed_manifest(seed)
    (seed / "MANIFEST.json").write_text(json.dumps({"from": str(run), "hashes": man}, indent=1))
    for p in seed.rglob("*"):
        p.chmod(0o555 if p.is_dir() else 0o444)
    return man


def check_start(run: Path, arms: list[str], expect: dict) -> list[str]:
    """Each memory arm's memory-start must hash the same as the seed it was given (or as nothing, for empty)."""
    bad = []
    for arm in arms:
        if arm not in MEM_ARMS:
            continue
        for part in ("automem",) + (("knowledge",) if arm == "pmem" else ()):
            got = tree_hash(run / arm / "memory-start" / part)
            want = expect.get(arm, {}).get(part, "empty")
            if got != want:
                bad.append(f"{arm} {part} started as {got}, seed is {want}")
    return bad


def disagreed(item: dict, st: dict) -> bool:
    """For a stage if-disagree item: did some arm get different verdicts in the earlier items of the same case?"""
    start = lambda m: ",".join(p for p in m.split(",") if p and not p.startswith("record:")) or "empty"  # starting memory
    same = [it["queue_id"] for it in queue() if it["queue_id"] != item["queue_id"] and it["case_id"] == item["case_id"]
            and it["scenario"] == item["scenario"] and it["arms"] == item["arms"]
            and start(it["memory"]) == start(item["memory"]) and it.get("stage") != "if-disagree"]
    seen: dict[str, set] = {}
    for qid in same:
        for arm, v in (st.get(qid, {}).get("verdicts") or {}).items():
            seen.setdefault(arm, set()).add(v)
    return any(len(v) > 1 for v in seen.values())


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
            "reproduced": "n/a (plain)" if arm.startswith("plain") else (
                f"prodproxy calls: {judged[arm].get('prodproxy_calls', 0)}" if "prodproxy_calls" in judged.get(arm, {})
                else reproduced(run / arm / "CONTEXT.md")),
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
    if item.get("stage") == "if-disagree" and not disagreed(item, st):
        log(f"{qid}: the earlier runs of this case agreed for every arm; no third run needed")
        st[qid] = {"status": "skipped", "why": "earlier runs agreed"}
        return True
    experiment, exps, vscen = RUNNERS[item["runner"]]
    env = dict(os.environ, SCENARIO=item["scenario"], ARMS=item["arms"])
    base = item["scenario"].removesuffix("-library")  # library mode replays the same production
    rec = recorded(base, exps, vscen(base)) if item["signals_from"] == "reuse" else None
    if rec:
        env["SIGNALS_FROM"] = str(rec)
    mem = item["memory"]
    specs = dict(p.split(":", 1) for p in mem.split(",") if p.startswith(("seed:", "record:")))
    seed_name, record_name = specs.get("seed"), specs.get("record")
    expect: dict = {}
    if seed_name:
        seed = SUITE / "seeds" / seed_name
        if not (seed / "MANIFEST.json").exists():
            log(f"{qid}: no frozen seed {seed_name} yet; skipped (run its record item first)")
            st[qid] = {"status": "blocked", "why": f"needs seed {seed_name}"}
            return True
        expect = json.loads((seed / "MANIFEST.json").read_text())["hashes"]
        if seed_manifest(seed) != expect:
            log(f"{qid}: the seed {seed_name} no longer matches its manifest; not running")
            st[qid] = {"status": "failed", "why": f"seed {seed_name} changed since it was frozen"}
            return False
        env["SEED_DIR"] = str(seed)
    elif mem == "seed":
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
    else:
        env.pop("SEED_DIR", None)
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
    if item["runner"] == "research":
        ok = rc == 0 and (run / "RESULTS.md").exists()
        st[qid].update(status="done" if ok else "failed",
                       why="" if ok else " | ".join((run / "run.log").read_text(errors="ignore").splitlines()[-3:]))
        save(st)
        log(f"{qid}: {'done' if ok else 'FAILED'}: {run / 'RESULTS.md' if ok else st[qid]['why']}")
        return ok
    if rc != 0 or not (run / "judge" / "judge.json").exists():
        tail = (run / "run.log").read_text(errors="ignore").splitlines()[-3:]
        st[qid].update(status="failed", why=" | ".join(tail))
        save(st)
        log(f"{qid}: FAILED: {' | '.join(tail)}")
        return False
    arms = item["arms"].split()
    bad = check_start(run, arms, expect)
    if bad:
        st[qid].update(status="failed", why="starting memory differs from the seed: " + "; ".join(bad))
        save(st)
        log(f"{qid}: FAILED: starting memory differs from the seed: {'; '.join(bad)}")
        return False
    if record_name:
        man = freeze_seed(run, record_name, arms)
        st[qid]["seed"] = man
        log(f"{qid}: froze seed {record_name}: " + ", ".join(f"{a} {m['automem']}/{m['knowledge']}" for a, m in man.items()))
        if all(m["automem"] == "empty" and m["knowledge"] == "empty" for m in man.values()):
            log(f"{qid}: note: neither arm holds any memory at the end, so items seeded from {record_name} start empty")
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


LEFTOVERS = [str(Path.home() / d) + "/" for d in ("lsmdb-exp", "pgidle-exp", "pgorders-exp", "pgpooler-exp", "rdfailover-exp", "chscale-exp", "pgfailover-exp", "bqworker-exp", "rdpoints-exp")]


def sweep() -> None:
    """Stop processes a finished experiment left behind (a replica's server and its supervisor, say), so they don't
    hold ports or CPU when the next item starts. Only processes running from the experiments' own folders."""
    for _ in range(2):  # twice: a supervisor may restart its server once before it stops itself
        found = []
        for pat in LEFTOVERS:
            r = subprocess.run(["pgrep", "-fl", pat], capture_output=True, text=True)
            if r.stdout.strip():
                found.append(r.stdout.strip())
                subprocess.run(["pkill", "-f", pat])
        if not found:
            return
        log("stopped processes left by an earlier experiment: " + " | ".join(found)[:400])
        time.sleep(5)


LOADED = Path(__file__).resolve().read_bytes()


def pull() -> None:
    """SUITE_AUTO_PULL=1: fast-forward this checkout before each item; restart the runner if the runner changed."""
    if os.environ.get("SUITE_AUTO_PULL") != "1":
        return
    if subprocess.run(["git", "-C", str(PP), "status", "--porcelain", "--untracked-files=no"],
                      capture_output=True, text=True).stdout.strip():
        log("auto-pull: this checkout has local changes; not pulling")
        return
    me = Path(__file__).resolve()
    before = LOADED  # what this process is running, so a pull made by hand in between still restarts it
    r = subprocess.run(["git", "-C", str(PP), "pull", "--ff-only", "-q"], capture_output=True, text=True)
    if r.returncode != 0:
        log(f"auto-pull failed, carrying on with what is here: {r.stderr.strip()[-200:]}")
        return
    head = subprocess.run(["git", "-C", str(PP), "log", "--oneline", "-1"], capture_output=True, text=True).stdout.strip()
    if me.read_bytes() != before:
        log(f"auto-pull: now at {head}; the runner changed, restarting it")
        os.execv(sys.executable, [sys.executable, str(me), "_work", os.environ.get("SUITE_LEFT", "10000")])


MAX_ATTEMPTS = 2          # an item that fails this many times is set aside, so one broken case can't hold the queue
PAUSE_S = 900             # after two failures in a row, or with nothing to run, wait this long and look again
FINISHED = ("done", "running", "judged, no verdict", "skipped", "gave up")


def work(n: int) -> None:
    """Never gives up on the queue: after two failures in a row it pauses, clears leftovers and tries again; an item
    that fails MAX_ATTEMPTS times is set aside. With SUITE_AUTO_PULL=1 it also waits for new items instead of exiting.
    A file named PAUSE in the state folder holds the queue (anyone with access to the folder can pause it remotely)."""
    done_now, fails, tried, paused = 0, 0, set(), False
    waiting: set = set()  # items skipped for a missing program; checked again after the next item runs
    keep = os.environ.get("SUITE_AUTO_PULL") == "1"
    while done_now < n:
        if (SUITE / "PAUSE").exists():
            if not paused:
                log("PAUSE file found: holding the queue until it is removed")
            paused = True
            time.sleep(60)
            continue
        if paused:
            log("PAUSE file removed: carrying on")
            paused = False
        while busy():
            log("another experiment is running; waiting for it to finish")
            time.sleep(300)
        os.environ["SUITE_LEFT"] = str(n - done_now)
        pull()
        st = state()
        adopt(st)
        for it in queue():  # an item skipped for a runner this version now has gets its turn
            s_ = st.get(it["queue_id"], {})
            if s_.get("status") == "skipped" and str(s_.get("why", "")).startswith("runner ") and it["runner"] in RUNNERS:
                st.pop(it["queue_id"])
                save(st)
        # read the queue again every time, so items added while the runner works are picked up
        # research (model-terrarium) comes first: Niranjan's priority; everything else runs when no research is waiting
        item = next((it for it in sorted(queue(), key=lambda it: it["runner"] != "research") if it["queue_id"] not in tried and it["queue_id"] not in waiting
                     and it.get("stage") != "hold" and st.get(it["queue_id"], {}).get("status") not in FINISHED), None)
        if item is None:
            if not keep:
                break
            log(f"nothing to run now; looking again in {PAUSE_S // 60} minutes")
            time.sleep(PAUSE_S)
            tried, waiting = set(), set()
            continue
        qid = item["queue_id"]
        missing = [c for c in PREREQS.get(item["runner"], []) if not shutil.which(c)]
        if missing:
            if st.get(qid, {}).get("status") != "waiting":
                log(f"{qid}: waiting: needs {', '.join(missing)} on this machine (macOS: {INSTALL.get(item.get('runner', ''), 'brew install ' + ' '.join(missing))})")
            st.setdefault(qid, {}).update(status="waiting", why=f"needs {', '.join(missing)}")
            save(st)
            waiting.add(qid)
            continue
        tried.add(qid)
        waiting = set()  # an item is about to run: waiting items get another look before the next one
        attempts = st.get(qid, {}).get("attempts", 0) + 1
        sweep()
        ok = run_item(item, st)
        st.setdefault(qid, {})["attempts"] = attempts
        if not ok and attempts >= MAX_ATTEMPTS:
            st[qid]["status"] = "gave up"
            log(f"{qid}: failed {attempts} times; set aside so the rest of the queue can run")
        save(st)
        done_now += 1
        fails = 0 if ok else fails + 1
        if fails >= 2:
            log(f"two failed items in a row: pausing {PAUSE_S // 60} minutes, then clearing leftovers and trying again")
            time.sleep(PAUSE_S)
            sweep()
            tried, fails = set(), 0
            continue
        time.sleep(20)
    log(f"queue: stopped after {done_now} item(s)")


def status() -> None:
    st = state()
    items = queue()
    print(f"{'item':6} {'case':22} {'arms':18} {'status':10} details")
    for it in items:
        s = st.get(it["queue_id"], {})
        det = s.get("verdicts") or s.get("why") or s.get("run_dir") or it["purpose"]
        shown = s.get("status") or ("held" if it.get("stage") == "hold" else "queued")
        print(f"{it['queue_id']:6} {it['case_id']:22} {it['arms']:18} {shown:10} {det}")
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
    for run in sorted([*EXPS.glob("2*"), *RUNNERS["pgorders"][1].glob("2*"), *RUNNERS["pgidle"][1].glob("2*"), *RUNNERS["pgpooler"][1].glob("2*"), *RUNNERS["rdfailover"][1].glob("2*"), *RUNNERS["pgfailover"][1].glob("2*"), *RUNNERS["chscale"][1].glob("2*"), *RUNNERS["bqworker"][1].glob("2*"), *RUNNERS["rdpoints"][1].glob("2*")], key=lambda p: p.name)[-1:]:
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
