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
print("ALL OK (suite runner)")
