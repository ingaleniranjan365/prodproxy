"""The suite queue runner, driven by a stub experiment that replays saved LSM-DB results."""
import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ.update(SUITE_STATE_DIR=str(tmp / "state"), SUITE_EXPERIMENTS_DIR=str(tmp / "exps"))
stub = tmp / "stub.sh"
# the stub plays one saved run: run 1's judged results for restart-loss, run 3's for merge-stale. With memory on,
# it records a fix into the trial memory folder, as the prodproxy arm would.
stub.write_text(f"""#!/usr/bin/env bash
set -e
case "$SCENARIO" in restart-loss) SRC={ROOT}/examples/lsmdb/results/20261219-run1 ;; *) SRC={ROOT}/examples/lsmdb/results/20261220-run3-merge-stale ;; esac
cp -R "$SRC/judge" "$RUN/"; for a in plain prodproxy; do cp -R "$SRC/$a" "$RUN/"; echo 600 > "$RUN/$a/seconds"; done
echo "env SIGNALS_FROM=${{SIGNALS_FROM:-}} MEMORY_FROM=${{MEMORY_FROM:-}} TRIAL_KNOWLEDGE_DIR=${{TRIAL_KNOWLEDGE_DIR:-}}" > "$RUN/env.txt"
mkdir -p "$RUN/production"; echo "$SCENARIO" > "$RUN/production/scenario"; echo '{{}}' > "$RUN/production/requests.jsonl"
if [ -n "${{TRIAL_KNOWLEDGE_DIR:-}}" ]; then mkdir -p "$TRIAL_KNOWLEDGE_DIR/lsmdb/fixes"; echo '{{}}' > "$TRIAL_KNOWLEDGE_DIR/lsmdb/fixes/x.json"; fi
""")
os.environ["SUITE_EXPERIMENT"] = str(stub)
queue = tmp / "queue.csv"  # a fixed queue for the test, independent of suite/queue.csv
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
q001,0,lsmdb-merge-stale,lsmdb,merge-stale,plain prodproxy,reuse,,a
q002,0,lsmdb-restart-loss,lsmdb,restart-loss,plain prodproxy,reuse,seed,b
q003,0,lsmdb-merge-stale,lsmdb,merge-stale,prodproxy memory,reuse,from:q002,c
q004,0,lsmdb-big-values,lsmdb,big-values,prodproxy memory,reuse,from:q003,d
""")
os.environ["SUITE_QUEUE"] = str(queue)
sys.path.insert(0, str(ROOT / "suite"))
import run as runner  # noqa: E402

q = runner.queue()
assert [x["queue_id"] for x in q][:3] == ["q001", "q002", "q003"]
assert runner.reproduced(ROOT / "examples/lsmdb/results/20261219-run1/prodproxy/CONTEXT.md").startswith("yes (before replay error rate 8.2%")

runner.busy = lambda: False
runner.time.sleep = lambda s: None
runner.work(3)
st = runner.state()
assert st["q001"]["status"] == "done" and st["q001"]["production"] == "live", st["q001"]  # nothing recorded yet
assert st["q002"]["status"] == "done" and st["q002"]["production"] == "live", st["q002"]  # first restart-loss run
assert st["q003"]["run_dir"] != st["q001"]["run_dir"]  # same scenario, same minute: separate folders
assert "TRIAL_KNOWLEDGE_DIR=" + str(tmp / "state" / "memory" / "q002") in (Path(st["q002"]["run_dir"]) / "env.txt").read_text()
assert st["q003"]["status"] == "done"
env3 = (Path(st["q003"]["run_dir"]) / "env.txt").read_text()
assert "MEMORY_FROM=" + str(tmp / "state" / "memory" / "q002") in env3 and "SIGNALS_FROM=" + str(tmp / "exps") in env3, env3

rows = list(csv.DictReader((tmp / "state" / "runs.local.csv").open()))
assert len(rows) == 6 and rows[0]["case_id"] == "lsmdb-merge-stale"
r1 = [r for r in rows if r["case_id"] == "lsmdb-restart-loss"]
assert {r["arm"]: r["verdict"] for r in r1} == {"plain": "regressed", "prodproxy": "fixed"}, r1
assert [r for r in r1 if r["arm"] == "prodproxy"][0]["reproduced"].startswith("yes")
out = subprocess.run([sys.executable, str(ROOT / "suite/run.py"), "status"], capture_output=True, text=True, env=os.environ).stdout
assert "q004" in out and "queued" in out and "score" in out, out

# a runner restarted mid-run: the earlier runner's item is finished by the new one, and items added later are picked up
orphan = tmp / "exps" / "orphan-restart-loss"
orphan.mkdir(parents=True)
subprocess.run(["bash", str(stub)], env=dict(os.environ, SCENARIO="restart-loss", RUN=str(orphan)), check=True)
st = runner.state()
st["q005"] = {"status": "running", "run_dir": str(orphan)}
runner.save(st)
queue.write_text(queue.read_text() + "q005,0,lsmdb-restart-loss,lsmdb,restart-loss,plain prodproxy,reuse,,e\n"
                 + "q006,0,lsmdb-merge-stale,lsmdb,merge-stale,plain prodproxy,reuse,,f\n")
runner.work(99)
st = runner.state()
assert st["q005"]["status"] == "done" and st["q005"]["verdicts"]["prodproxy"] == "fixed", st["q005"]
assert st["q006"]["status"] == "done", st["q006"]

# memory arms: repeats of one bug start from the same frozen seed; a chain of related bugs builds on it
stub2 = tmp / "stub-mem.sh"
stub2.write_text(f"""#!/usr/bin/env bash
set -e
log() {{ echo "$*"; }}; fail() {{ echo "STOPPED: $*"; exit 1; }}
. {ROOT}/suite/memarms.sh
SRC={ROOT}/examples/lsmdb/results/20261220-run3-merge-stale
cp -R "$SRC/judge" "$RUN/"
python3 - "$RUN/judge/judge.json" <<'PY'
import json, sys
p = sys.argv[1]; j = json.load(open(p)); j["plainmem"] = j["plain"]; j["pmem"] = j["prodproxy"]; json.dump(j, open(p, "w"))
PY
mkdir -p "$RUN/production"; echo "$SCENARIO" > "$RUN/production/scenario"; echo '{{}}' > "$RUN/production/requests.jsonl"
for arm in $ARMS; do
  src=plain; [ "$arm" = pmem ] && src=prodproxy
  mkdir -p "$RUN/$arm"; cp "$SRC/$src/report.md" "$RUN/$arm/"; echo 600 > "$RUN/$arm/seconds"
  T="$RUN/trial-$arm"; mkdir -p "$T"; OUT="$RUN/$arm"
  mem_setup "$arm" "$T" "$OUT"
  echo "- learned in $(basename "$RUN")" >> "$T/.automem/MEMORY.md"   # the agent writes memory as it works
  [ "$arm" = pmem ] && {{ mkdir -p "$T/.knowledge/lsmdb/fixes"; echo "{{}}" > "$T/.knowledge/lsmdb/fixes/$(basename "$RUN").json"; }}
  mem_collect "$arm" "$T" "$OUT"
done
""")
os.environ["SUITE_EXPERIMENT"] = str(stub2)
runner.RUNNERS["lsmdb"] = (str(stub2), *runner.RUNNERS["lsmdb"][1:])
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
m1,0,lsmdb-restart-loss,lsmdb,restart-loss,plainmem pmem,,record:A,seed bug
m2,0,lsmdb-merge-stale,lsmdb,merge-stale,plainmem pmem,,"seed:A,record:B",related bug, first run
m3,0,lsmdb-merge-stale,lsmdb,merge-stale,plainmem pmem,,seed:A,related bug, second run
m4,if-disagree,lsmdb-merge-stale,lsmdb,merge-stale,plainmem pmem,,seed:A,third run only if they disagree
m5,0,lsmdb-big-values,lsmdb,big-values,plainmem pmem,,seed:B,next bug in the chain
m6,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,first task on a project
""")
runner.work(99)
st = runner.state()
for qid in ("m1", "m2", "m3", "m5", "m6"):
    assert st[qid]["status"] == "done", (qid, st[qid])
assert st["m4"]["status"] == "skipped", st["m4"]  # m2 and m3 agreed
seeds = tmp / "state" / "seeds"
A = json.loads((seeds / "A" / "MANIFEST.json").read_text())["hashes"]
B = json.loads((seeds / "B" / "MANIFEST.json").read_text())["hashes"]
assert A["plainmem"]["automem"] != "empty" and A["pmem"]["knowledge"] != "empty" and A["plainmem"]["knowledge"] == "empty", A
assert B["pmem"]["automem"] != A["pmem"]["automem"]  # the chain grew
r2, r3, r5 = (Path(st[q]["run_dir"]) for q in ("m2", "m3", "m5"))
for arm in ("plainmem", "pmem"):  # the two runs of the same bug started identically, though m2 wrote more memory
    assert runner.tree_hash(r2 / arm / "memory-start" / "automem") == runner.tree_hash(r3 / arm / "memory-start" / "automem") == A[arm]["automem"]
    assert runner.tree_hash(r5 / arm / "memory-start" / "automem") == B[arm]["automem"]
assert "learned in" not in (Path(st["m6"]["run_dir"]) / "pmem" / "memory-start" / "automem").as_posix()
assert runner.tree_hash(Path(st["m6"]["run_dir"]) / "pmem" / "memory-start" / "automem") == "empty"
assert (seeds / "A" / "pmem" / "automem" / "MEMORY.md").stat().st_mode & 0o222 == 0  # frozen (read-only)
# a third run when the first two disagreed
st["m3"]["verdicts"] = {"plainmem": "not_fixed", "pmem": "fixed"}
st.pop("m4"); runner.save(st)
assert runner.disagreed({x["queue_id"]: x for x in runner.queue()}["m4"], st)
runner.work(99)
assert runner.state()["m4"]["status"] == "done"
# a seed changed after freezing: the item does not run
(seeds / "B" / "pmem" / "automem").chmod(0o755); (seeds / "B" / "pmem" / "automem" / "MEMORY.md").chmod(0o644)
(seeds / "B" / "pmem" / "automem" / "MEMORY.md").write_text("tampered")
st = runner.state(); st.pop("m5"); runner.save(st)
runner.work(99)
assert runner.state()["m5"]["status"] == "failed" and "changed" in runner.state()["m5"]["why"]
rows = list(csv.DictReader((tmp / "state" / "runs.local.csv").open()))
assert any(r["arm"] == "plainmem" and r["reproduced"] == "n/a (plain)" for r in rows)

# a broken item doesn't stop the queue: two failures in a row pause, then retry; after MAX_ATTEMPTS it's set aside
bad = tmp / "stub-bad.sh"
bad.write_text("#!/usr/bin/env bash\necho '[00:00:00] STOPPED: port 8082 is in use' | tee \"$RUN/run.log\"\nexit 1\n")
bad.chmod(0o755)
good_runner = runner.RUNNERS["lsmdb"]
runner.RUNNERS["broken"] = (str(bad), *good_runner[1:])
runner.PAUSE_S = 0
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
f1,0,x,broken,merge-stale,plainmem pmem,,empty,always fails
f2,0,y,broken,merge-stale,plainmem pmem,,empty,always fails
g1,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,works
""")
import contextlib, io
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    runner.work(99)
st = runner.state()
assert st["f1"]["status"] == "gave up" and st["f1"]["attempts"] == runner.MAX_ATTEMPTS, st["f1"]
assert st["f2"]["status"] == "gave up" and st["g1"]["status"] == "done", (st["f2"], st["g1"])
assert "pausing" in buf.getvalue() and "set aside" in buf.getvalue(), buf.getvalue()[-500:]

# an item whose runner needs a program this machine lacks waits, and isn't counted as a failure
runner.RUNNERS["needsprog"] = runner.RUNNERS["lsmdb"]
runner.PREREQS["needsprog"] = ["no-such-program-xyz"]
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
w1,0,x,needsprog,merge-stale,plainmem pmem,,empty,needs a program
g2,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,works
""")
with contextlib.redirect_stdout(io.StringIO()) as b2:
    runner.work(99)
st = runner.state()
assert st["w1"]["status"] == "waiting" and "attempts" not in st["w1"] and st["g2"]["status"] == "done", (st["w1"], st["g2"])
assert "brew install no-such-program-xyz" in b2.getvalue()

# once the program is installed, a waiting item runs before the items queued after it that haven't started
runner.PREREQS["needsprog"] = []
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
w1,0,x,needsprog,merge-stale,plainmem pmem,,empty,needed a program, now there
g3,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,works
""")
with contextlib.redirect_stdout(io.StringIO()):
    runner.work(1)
assert runner.state()["w1"]["status"] == "done", runner.state()["w1"]

# a held item stays in the queue untouched while the items after it run
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
h1,hold,x,lsmdb,merge-stale,plainmem pmem,,empty,held for later
g4,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,works
""")
with contextlib.redirect_stdout(io.StringIO()):
    runner.work(99)
st = runner.state()
assert "h1" not in st and st["g4"]["status"] == "done", st

# an item skipped because its runner didn't exist yet runs once this version has the runner
queue.write_text("""queue_id,stage,case_id,runner,scenario,arms,signals_from,memory,purpose
r1,0,oss-x,lsmdb,merge-stale,plainmem pmem,,empty,its runner arrived later
""")
st = runner.state()
st["r1"] = {"status": "skipped", "why": "runner lsmdb", "attempts": 1}
runner.save(st)
with contextlib.redirect_stdout(io.StringIO()):
    runner.work(99)
assert runner.state()["r1"]["status"] == "done", runner.state()["r1"]
print("ALL OK (suite runner)")
