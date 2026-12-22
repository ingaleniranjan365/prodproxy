# Status: where the suite stands

Read this first when picking the project up again. Updated 22 Dec 2026.

## The goal, for now

100 test cases, run on one laptop (no cloud, no API budget), in priority order from [BACKLOG.md](BACKLOG.md). Each case is
run once with plain Claude Code and once with Claude Code and prodproxy, blind, and graded by a hidden judge
(fixed, not fixed, regressed or unconfirmed). This is a long-running project: it advances in bursts, and the repo is
the record between them.

At about 2 hours per case (both arms side by side, then the judge), the Mac does up to about 12 cases a day, if the
Max plan's usage allows. So 100 cases is weeks of evenings and weekends, not one sitting.

## Queue notes

- **q011, big values of 20-58 KB** (added 20 Dec): the big-values case again, with the long frames about 20-58 KB
  instead of 1.5-4.5 KB (`scenarios/big-values-20kb.env`, `BIG_CAMPAIGNS=320-900`). LSM-DB's 1,000-byte record limit
  came from its competition brief; this checks the result holds for values far past it. It runs right after q001.
- The runner reads `queue.csv` again before every item, so items added while it works are picked up. A runner that
  is stopped and started again finishes the item the old runner left running.

## Cases and runs

About 40 bugs, each run at least twice from identical memory, plus a third run where an arm's two verdicts disagree.
Each run tests the harness against the checklist in GOAL.md; real, well-known bugs become showcases. The goal is in [GOAL.md](../docs/GOAL.md); how runs are done is in [STUDY_PLAN.md](../docs/STUDY_PLAN.md).
Candidate bugs are screened in [candidates.csv](candidates.csv) before they're built.

## Results so far

| Case | Runs | Plain | prodproxy |
|---|---|---|---|
| LSM-DB restart-loss | 3 | 2 fixed, 1 regressed (39% slower, while claiming it was faster) | 3 fixed |
| LSM-DB merge-stale | 2 | fixed both times, faster (13–17 min); run 6 version 11% slower, inside tolerance | fixed both times (26–27 min, cheaper); kept the speed |
| LSM-DB big-values | 3 | runs 4 and 7 not fixed (rejected big frames as "the documented limit"; run 7's frames were 20–58 KB), run 5 fixed (stored them, "assuming" they should be); 24–45 min | fixed all three times, from production's frame sizes; 17–27 min; over-claimed restart fixes once |
| node-postgres #3884 (orders) | 1 | fixed in 9 min (inferred the slow warehouse from the code) | fixed in 5 min, cheaper |

Since then: ioredis #1907, clickhouse-go #1464 and the Aurora-style PostgreSQL failover, with Claude Code's memory
on and off (the README's table and EXPERIMENTS.md have every run). Score so far (K Prize formula, both memory settings
together): plain −0.03 (16 fixed, 17 wrong, 6 unconfirmed), prodproxy 0.71 (34 fixed, 5 wrong, 2 unconfirmed), after the node-postgres library runs u03 and u04 on 22 Dec.
Memory on is the normal setup from now on ([suite README](README.md#memory)).
Details: [EXPERIMENTS.md](../docs/EXPERIMENTS.md).

## Running now

- The pilot queue (q001–q004) ran on 20 Dec. The two memory tests ([run 11](../examples/lsmdb/results/20261221-run11-memory-merge-stale/README.md),
  [run 12](../examples/lsmdb/results/20261221-run12-memory-big-values/README.md)): both arms fixed both bugs, and
  the arm with memory was 27% and 35% faster and 39% and 26% cheaper.
- The queue stopped at 23:55 on 20 Dec: q004 left an LSM-DB server on port 8082, so n01 and n02 stopped at their
  port check before any agent ran. The runner now clears such leftovers before each item; n01 and n02 run again when
  it's restarted.
- From 21 Dec the queue runs the arms with memory on, **plainmem** (Claude Code with its auto memory) and **pmem** (prodproxy
  with auto memory and project memory), as set out in [STUDY_PLAN.md](../docs/STUDY_PLAN.md):
  - n01–n06: node-postgres #2112 and #3884, twice each (a third time if an arm's verdicts disagree). First task on
    each project, so both arms start empty, and every repeat starts empty.
  - n07–n09: node-postgres #2327 (prepared statements behind PgBouncer), built and validated on 21 Dec; runs right
    after l01. Needs `brew install pgbouncer` on the Mac; until then these items wait, without counting as failures.
  - l01–l09: a chain of three LSM-DB bugs. Restart-loss starts empty; merge-stale starts from what each arm remembered
    after restart-loss; big-values (20 KB) from what each remembered after both. Repeats of a bug start from the same
    frozen memory, checked by hash.
- The runner pulls new commits before each item (`SUITE_AUTO_PULL=1`), so cases added during the night are picked up.

## To pick it up again

1. On the Mac: `cd ~/portfolio/prodproxy && python3 suite/run.py status` shows the queue and the score so far.
2. Publish what finished: `python3 suite/merge_runs.py .prodproxy/suite/runs.local.csv`, then update this page and
   commit. Or ask Claude to read the results from the Mac and publish them.
3. Add the next cases from [BACKLOG.md](BACKLOG.md) to [`queue.csv`](queue.csv), then `python3 suite/run.py start`.
4. New bug or idea? Add it to BACKLOG.md with a priority.

## Files

| File | What it is |
|---|---|
| [BACKLOG.md](BACKLOG.md) | bugs to test and features to build, by priority |
| [`cases.csv`](cases.csv) | cases that exist, with their state |
| [`queue.csv`](queue.csv) | runs waiting for the Mac (the tracker's queue) |
| [`runs.csv`](runs.csv) | every run's result, one row per arm (the tracker's record) |
| [`targets.csv`](targets.csv) | how the 100 cases split across kinds of bug |
| [README.md](README.md) | how verdicts, scores, the queue and publishing work |
| [SUITE_PLAN.md](../docs/SUITE_PLAN.md) | the plan and the reasoning behind it |
