# Status: where the suite stands

Read this first when picking the project up again. Updated 20 Dec 2026.

## The goal, for now

100 test cases, run on one laptop (no cloud, no API budget), in priority order from [BACKLOG.md](BACKLOG.md). Each case is
run once with plain Claude Code and once with Claude Code and prodproxy, blind, and graded by a hidden judge
(fixed, not fixed, regressed or unconfirmed). This is a long-running project: it advances in bursts, and the repo is
the record between them.

At about 2 hours per case (both arms side by side, then the judge), the Mac does up to about 12 cases a day, if the
Max plan's usage allows. So 100 cases is weeks of evenings and weekends, not one sitting.

## Results so far

| Case | Runs | Plain | prodproxy |
|---|---|---|---|
| LSM-DB restart-loss | 2 | 1 fixed, 1 regressed (39% slower, while claiming it was faster) | 2 fixed |
| LSM-DB merge-stale | 1 | fixed, in half the time | fixed |
| LSM-DB big-values | 1 done, 1 in progress | not fixed: kept the 1,000-byte limit and rejected big frames (45 min, $2.55) | fixed: saw production's frame sizes and stored them (18 min, $2.06); over-claimed restart fixes outside the ticket |

Score so far (K Prize formula): plain 0.0 (2 fixed, 2 wrong), prodproxy 1.0 (4 fixed), over 4 runs. Far too few to
mean much. Bugs visible in the code didn't separate the arms. The first bug whose trigger was outside the code
(big-values) did, in prodproxy's favour. Details: [EXPERIMENTS.md](../docs/EXPERIMENTS.md).

## Running now

- On the Mac: the big-values batch. Run 4 finished at 13:36 ([results](../examples/lsmdb/results/20261220-run4-big-values/README.md));
  run 5 started at 13:36 and should end around 15:40.
- Waiting on the Mac: a command that, once the batch ends, pulls the code and starts the queue
  ([`queue.csv`](queue.csv), 8 runs, about 16 hours). It includes the first open-source case, phantom orders from
  node-postgres #3884 (q008, second in line), and the memory test (q002–q004).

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
