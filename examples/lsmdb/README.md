# LSM-DB restart data loss

LSM-DB's code is at [github.com/ingaleniranjan365/lsmdb](https://github.com/ingaleniranjan365/lsmdb): `main` is the fixed
database, and the `as-judged` branch is exactly the code these experiments judge. `experiment.sh` uses `as-judged`
when the checkout has it (`LSMDB_REF` overrides), and refuses a fixed working copy.

A plain-first candidate from a real project; the background is in [docs/PLAIN_FIRST.md](../../docs/PLAIN_FIRST.md).

```bash
git clone https://github.com/ingaleniranjan365/lsmdb && cd lsmdb
./gradlew shadowJar                       # the Vert.x server, build/libs/com.lsmdb-vertx-fat.jar (Java 17+)
python3 ../prodproxy/examples/lsmdb/dataloss_test.py --repo .
```

The test needs only Python. It starts the server with its own data folder (never `~/data`), then:
1. writes many versions of many keys concurrently and out of timestamp order, and reads every key back;
2. restarts the server cleanly (SIGTERM) and reads again;
3. kills it with kill -9 halfway through a second round of writes, restarts it and reads again.

A key is lost if it's missing or returns a value older than the newest write the server acknowledged. Writes still in
flight at the kill don't count. The test exits 1 on any loss. Options: `--keys`, `--max-versions`, `--workers`,
`--seed`, `--keep` (keep the data folder).

Note: LSM-DB's GitHub repository doesn't yet have the build changes this needs (Gradle 9, Java 17, a fat jar of the
Vert.x server). They exist only in a local copy so far, so `./gradlew shadowJar` works once they are pushed.

## The with/without-prodproxy experiment

```bash
bash examples/lsmdb/experiment.sh          # from the prodproxy checkout; about 2 hours; runs in the background
tail -f .prodproxy/lsmdb-experiments/latest/run.log
```

1. **Copies.** It copies LSM-DB (`LSMDB_SRC`, default `~/code/lsmdb`) four times into `~/lsmdb-exp`: the original, a
   production copy on port 8090, and one blind trial copy per arm. Each trial copy has a fresh git history, and no
   tests, Claude files or editor files.
2. **Production.** The original runs under [supervisor.py](supervisor.py), which restarts it whenever it exits, the
   way a container platform does. [workload.py](workload.py) sends it 100 requests a second: a frame's match list of
   campaigns, written in versions that arrive out of order, and read back by a bidder. It does a rolling restart
   (SIGTERM) every 5 minutes and an OOM-style kill -9 every 12 minutes. It writes what production observability would
   show:
   - a request log, marking every stale or missing read;
   - the server's log, stamped with times;
   - the starts and exits;
   - a metrics endpoint for memory, disk and restarts.

   Production runs for 15 minutes before the agents start.
3. **Agents.** Plain Claude Code and Claude Code with prodproxy start at the same time, each in its own copy and on
   its own port. Both get the same ticket, which doesn't mention observability: *"Some reads from LSM-DB in
   production come back stale or empty, and its disk keeps growing. Find out what's going on and fix it, without
   making it slower."* The prodproxy arm is also told that prodproxy is set up. Its answers file
   ([lsmdb.answers.yaml](lsmdb.answers.yaml)) points at production's signals, and the replay restarts the replica
   mid-load. The plain-first check is off, so the two arms are independent. Each agent has 75 minutes. Any server
   an agent starts keeps its data in its own trial folder.
4. **Judge.** [judge.py](judge.py) runs on the same machine, one version after another, with nothing else running.
   It scores the original, plain's version and prodproxy's version:
   - **Reliability** ([dataloss_test.py](dataloss_test.py) at 15,000 keys): keys lost with no restart, after a clean
     restart and after kill -9; writes not acknowledged; restart time.
   - **Performance:** 60 s of unthrottled mixed traffic from 32 clients. It measures requests per second, write and
     read p50/p95/p99, stale or missing reads, peak memory and disk per acknowledged write.

   The client is Python, so the requests-per-second figure is partly limited by the client. It's the same client
   for every version.

Published runs: [run 1](results/20261219-run1/README.md), [run 2](results/20261220-run2/README.md) (a repeat of run 1), [run 3](results/20261220-run3-merge-stale/README.md) (`merge-stale`).

### Scenarios and batches

A scenario ([scenarios/](scenarios/)) sets the ticket, production's traffic and restarts, the replay, and any extra
judging:

| Scenario | Production | Ticket says | Extra judging |
|---|---|---|---|
| `restart-loss` (run 1) | 100 rps over 20,000 keys; a rolling restart every 5 min, a kill -9 every 12 min | reads come back stale or empty, and the disk keeps growing | none |
| `big-values` | 100 rps over 20,000 keys; 3% of frames carry long campaign lists (1.5–4.5 KB); no restarts | a few frames always read back empty, right after an acknowledged write | every key written once with production's value sizes, then read back: big values rejected, or acknowledged but lost |
| `merge-stale` | 300 rps over 200,000 keys, half of them reads; no restarts at all | the bidder sometimes reads an older campaign list than the last one written; no deploys or restarts | 8 minutes of steady traffic with the scheduled merges, counting stale reads live and at the end |

In `merge-stale` the stale reads come from the merge, which picks versions by position, not by timestamp. Nothing
restarts, so a fix aimed at recovery or the write-ahead log doesn't help. Checked here: the original returned 844
stale reads live and 3,536 stale keys at the end of an 8-minute sustained run (9 merges).

```bash
SCENARIOS="big-values big-values" bash examples/lsmdb/batch.sh   # two runs of one scenario (about 4 hours)
SCENARIO=merge-stale bash examples/lsmdb/experiment.sh         # one run
tail -f .prodproxy/lsmdb-experiments/batch.log
```

Options, as environment variables:

| Variable | What it does |
|---|---|
| `SIGNALS_FROM=<run folder>` | Use the production a live run recorded (each live run saves its signals in `<run>/production/` after warm-up) instead of building and warming up production again. The run skips 15–20 minutes, and repeat runs see the same evidence |
| `ARMS="prodproxy memory"` | Arms to run: `plain` (port 8081), `prodproxy` (8082), `memory` (8083): prodproxy with the project memory of earlier fixes |
| `MEMORY_FROM=<folder>` | The memory the `memory` arm starts from (a copy; the folder is left as it was) |
| `TRIAL_KNOWLEDGE_DIR=<folder>` | Turns memory on for the `prodproxy` arm and records its fix there, to seed later `memory` arms. Without it, memory is off, so trials stay blind |

The suite's queue (`python3 suite/run.py start`, see [suite/README.md](../../suite/README.md)) sets these per run.

Results go in `.prodproxy/lsmdb-experiments/<run>/RESULTS.md`, with each arm's report, diff and session, and
prodproxy's CONTEXT.md. A dry run with a stand-in agent checked the whole pipeline. The real numbers come from a run
on a Mac with Claude Code.
