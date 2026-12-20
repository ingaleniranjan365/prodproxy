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
| LSM-DB big-values | 2 in progress | — | — |

Score so far (K Prize formula): plain 0.333, prodproxy 1.000, over 3 runs. That is far too few to mean anything.
What it does show is that bugs visible in the code don't separate the arms. The cases that should are the ones whose
trigger is outside the code. Details: [EXPERIMENTS.md](../docs/EXPERIMENTS.md).

## Running now

- On the Mac: the big-values batch (2 runs), started 12:15 on 20 Dec, about 4 hours.
- Waiting on the Mac: a command that, once the batch ends, pulls the code and starts the queue
  ([`queue.csv`](queue.csv), 7 LSM-DB runs, about 14 hours). It includes the memory test (q002–q004).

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
