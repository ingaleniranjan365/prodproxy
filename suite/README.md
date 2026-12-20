# Suite tracker

The plan is [docs/SUITE_PLAN.md](../docs/SUITE_PLAN.md). These files track it.

| File | One row per | What it holds |
|---|---|---|
| [`targets.csv`](targets.csv) | kind of bug | how many cases each kind should get (5,000 in all), how many exist, where they come from, and whether prodproxy is expected to fit |
| [`cases.csv`](cases.csv) | case | project, kind, source, whether the trigger is outside the code, the ticket, the target check, and status (`planned`, `built`, `validated`, `retired`) |
| [`runs.csv`](runs.csv) | arm of a run | time, cost, blindness audit, whether the bug was reproduced before the fix, fail-to-pass result, pass-to-pass failures, the agent's claim, and the verdict |
| [`verdict.py`](verdict.py) | — | turns a judged run into verdicts, and scores each arm over `runs.csv` |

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
