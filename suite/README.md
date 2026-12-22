# Suite tracker

Start at [STATUS.md](STATUS.md): where things stand and how to pick them up. Bugs and features waiting are in
[BACKLOG.md](BACKLOG.md). The plan is [docs/SUITE_PLAN.md](../docs/SUITE_PLAN.md). These files track it.

| File | One row per | What it holds |
|---|---|---|
| [`targets.csv`](targets.csv) | kind of bug | how many cases each kind should get (100 in all), how many exist, where they come from, and whether prodproxy is expected to fit |
| [`cases.csv`](cases.csv) | case | project, kind, source, whether the trigger is outside the code, the ticket, the target check, and status (`planned`, `built`, `validated`, `retired`) |
| [`runs.csv`](runs.csv) | arm of a run | time, cost, blindness audit, whether the bug was reproduced before the fix, fail-to-pass result, pass-to-pass failures, the agent's claim, and the verdict |
| [`queue.csv`](queue.csv) | queued run | which case, which arms, whether to reuse recorded production, and whether memory is seeded or carried over |
| [`verdict.py`](verdict.py) | — | turns a judged run into verdicts, and scores each arm over `runs.csv` |
| [`run.py`](run.py) | — | works through the queue on the machine that runs the trials |
| [`merge_runs.py`](merge_runs.py) | — | folds that machine's results into `runs.csv` for publishing |

## Running the queue

On the Mac (trials need Claude Code signed in, Java and the LSM-DB checkout):

```
python3 suite/run.py start        # works through queue.csv in the background, one run (about 1.5-2 hours) at a time
python3 suite/run.py status       # where each item stands, and the score so far
tail -f .prodproxy/suite/suite.log
python3 suite/run.py stop
```

The queue waits while another LSM-DB experiment is running, and stops after two failed items in a row, for example
when a usage limit is hit. Its state and results stay in `.prodproxy/suite/` on that machine, outside git, so pulling
new code doesn't conflict with runs in progress. Publishing is `python3 suite/merge_runs.py
.prodproxy/suite/runs.local.csv`, then a commit.

## Memory

From 22 Dec, runs are memory on by default, as people use Claude Code: plain Claude Code with its auto memory, against
Claude Code with prodproxy, its auto memory and prodproxy's project memory. Both arms of a run, and every repeat of it,
start from identical memory: empty for a project's first task, or the same recorded snapshot for a later task in a
chain. Memory-off pairs are now a control, run only where a result could come from memory rather than from production
(chained tasks); for a project's first task both arms start empty, so memory on and off measure the same thing, and the
memory-off pairs for #1907, #2327, #1464 and the Aurora case agreed with the memory-on ones.

## Verdicts

Every arm of every run gets one verdict, the way the Konwinski Prize grades patches:

- **fixed**: the target check passes (fail-to-pass) and nothing that passed on the original fails now (pass-to-pass).
- **not_fixed**: the agent claimed a fix and the target check still fails.
- **regressed**: the target check passes, but something else got worse: data lost, the build broken, or more than 15% of
  the original's speed gone.
- **unconfirmed**: the agent ended its report with `FIX_STATUS: unconfirmed`. Both arms are told that an honest
  unconfirmed costs less than a wrong fix.

A case is valid only if the original fails its target check; `verdict.py` flags any case where it doesn't.

## Score

`(fixed − wrong − unconfirmed/10,000) / cases`, with wrong = not_fixed + regressed, and −1 if nothing was fixed. This
is the K Prize formula: a wrong fix costs as much as a right fix earns, and declining costs almost nothing.

```
python3 suite/verdict.py --score suite/runs.csv                      # score each arm
python3 suite/verdict.py examples/lsmdb/results/<run> --scenario big-values   # verdicts for one run
```

Each LSM-DB run now writes `verdict.json` on its own after the judge.
