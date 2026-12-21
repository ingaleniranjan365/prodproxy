# The 100-case suite: plan

> The goal changed on 21 Dec 2026: see [GOAL.md](GOAL.md). Cases are now chosen to test the harness and to show it on real bugs; how runs are done is in [STUDY_PLAN.md](STUDY_PLAN.md).

Goal: 100 test cases, each run once with plain Claude Code and once with Claude Code and prodproxy, on one laptop,
with no cloud and no API budget. Cases run in priority order from [`suite/BACKLOG.md`](../suite/BACKLOG.md), starting
with the kinds of bug where prodproxy is most likely to make a difference. The result should say, per kind of bug,
whether prodproxy fixes what a plain agent misses, at what extra cost, and why it fails where it fails. This is a
long-running project: it advances in bursts, and the repo is the record between them. Where it stands:
[`suite/STATUS.md`](../suite/STATUS.md).

## Why 100, on one laptop

The first plan was 5,000 cases. Measured costs ruled that out. From LSM-DB runs 1–3, each arm takes 13–31 minutes of
agent time and $1.15–3.42 at API prices. Each case also takes about 15–20 minutes of production warm-up and 12–40 minutes
of judging, shared by both arms. 5,000 cases would be over a year on one laptop, or about $20,000 of model use with
cloud machines. Machines would be cheap: ten small VMs for a week cost about $220. The model use is what costs, and
the Max plan is meant for one person at a keyboard, not ten servers.

100 cases fit on the Mac: at about 2 hours a case, up to about 12 a day when usage limits allow. That is too few to
measure small differences, but enough to see whether prodproxy wins, ties or loses in the kinds of bug it was built
for. Within one kind, 10–14 cases separate a difference of 30 points or more from noise; smaller differences need
more cases later. How the 100 split across kinds is in [`suite/targets.csv`](../suite/targets.csv): 86 where
prodproxy should help or might, 14 controls where it shouldn't.

What keeps a laptop run short:

1. **Recorded production.** A case's first run records production's signals; later runs replay the recording instead
   of warming production up again (`SIGNALS_FROM`). Done.
2. **Fast judges.** A fixed script and seed per case, the median of 3 speed runs where speed matters.
3. **One run at a time, arms side by side.** The queue (`suite/run.py`) runs both arms of a case at once, then the
   judge, then the next case.

## Order

| Step | Cases | What it settles |
|---|---|---|
| 1. LSM-DB, now | 3 cases, repeated, plus the memory test (queue q001–q007) | whether the harness, recording and verdicts hold up; whether memory helps |
| 2. Open bugs with timeouts | node-postgres #3884, asyncpg #1414 | the first real-world cases whose trigger is outside the code |
| 3. Planted bugs | about 40 in a fixed copy of LSM-DB, about 5 per kind | volume within each kind |
| 4. Rebuilt outages | about 8 in the Astronomy Shop | multi-service cases with stories |
| 5. More open bugs, and controls | the rest of the 100 | realism, and what prodproxy costs when it isn't needed |

## Where the cases come from

| Source | Cases (rough) | What it gives |
|---|---|---|
| **Planted bugs**: one template per kind of bug (a timeout, a pool size, a size limit, a retry without backoff, an unbounded cache, lock contention, a missing fsync), placed in a fixed copy of LSM-DB and later other small services | 50 | volume, with an exact reference fix and judge per case |
| **Open bugs in open-source projects**, reproduced and fixed locally (no pull requests, no comments) | 15 | the most realistic cases |
| **Rebuilt outages** ([OUTAGES.md](OUTAGES.md)) and the LSM-DB scenarios | 20 | hand-built cases with stories |
| **Controls**: bugs visible in the code, from GitHub issues fixed after June 2026 (collected the K Prize way) | 14 | what prodproxy costs when it isn't needed |

Every case is validated before it runs: the original must fail its judge, and a reference fix must pass it.

## What we take from the Konwinski Prize

The [Konwinski Prize](https://www.kaggle.com/competitions/konwinski-prize) (K Prize) was a Kaggle competition run by
Andy Konwinski: an AI gets real GitHub issues and must produce a patch. Round 1 (Dec 2024 – Jul 2025, 617 teams)
collected its test issues only after the submission deadline, so no model could have seen them. Each issue had a
30-minute limit, with no internet and open-weight models only. The winner closed 9 of 120 issues (7.5%) and skipped
91% of them. What carries over to this suite:

| K Prize | What it means here | Done |
|---|---|---|
| Score = (correct − wrong − skipped/10,000) / issues: a wrong patch costs as much as a right one earns | The same score per arm. A confident wrong fix is the failure prodproxy exists to prevent, so it should count against an arm, not count as zero | [`suite/verdict.py`](../suite/verdict.py) |
| Skipping was allowed and cheap | Agents may end with `FIX_STATUS: unconfirmed`. Both arms get the same instruction | LSM-DB ticket |
| A patch is judged by hidden tests: fail-to-pass (the issue's tests) and pass-to-pass (tests that already passed) | Every case's judge reports a target check (fail-to-pass) and the checks the original already passed (pass-to-pass: no data lost, still builds, speed within 15%). A fail-to-pass miss is `not_fixed`; a pass-to-pass miss is `regressed` | `verdict.py`; run 1's plain arm comes out `regressed` |
| Test issues collected after a cutoff, so there is no contamination | The control cases come from GitHub issues fixed after Opus 5.5's knowledge cutoff (June 2026), each with a test added by its fix | planned |
| The 2nd-place team called reproduction tests the most important part, and tracked how often their tests reproduced the issue | prodproxy already works this way: its playbook replays production-shaped traffic on the unfixed code first (the "before" replay), then fixes and replays "after". In LSM-DB runs 1–3 the "before" replay showed the bug every time (error rate 8.2% → 3.5%, 6.5% → 1.5%, 0.2% → 0). What's new is recording it: `runs.csv` gets a `reproduced` column, so a fix claimed without a failing "before" replay stands out | tracked |
| The 3rd-place team guessed each issue's difficulty first and skipped the hard ones | The plain-first choice is the same decision: is this bug worth prodproxy? The suite's results, per kind of bug, can turn that choice into a recommendation | after step 3 |
| Teams tracked each stage: correct file found, test reproduced, patch applied | `runs.csv` gets diagnostic columns: signals read, replay reproduced the problem, fix in the reference fix's files | `reproduced` done; the rest planned |
| One solution's 10 reruns scored 0.028 – 0.070 | Single runs are noisy. One run per arm per case is fine for totals per kind; a single case's comparison is not a result | — |

## The pipeline

1. **Case definition** (`case.yaml`): project and commit, bug patch, kind, ticket, how to record production, judge
   command, reference fix.
2. **Validate:** original fails, reference fix passes.
3. **Record:** run production once and save its signals.
4. **Run:** both arms, blind (fresh copies, no memory, no history), with the same ticket, tools and time cap.
5. **Judge:** score both versions the same way, then `suite/verdict.py` gives each arm fixed, not_fixed, regressed or
   unconfirmed.
6. **Track:** one row per arm in `suite/runs.csv`, with the verdict, a blindness check, wall time and cost. Kinds and
   targets are in `suite/targets.csv`.
7. **Diagnose** each case prodproxy ties or loses: did it read the signals, did the replay reproduce the problem,
   did its check match the judge? The answers become harness changes.

## Does project memory help?

prodproxy now records each fix in a project memory ([KNOWLEDGE.md](KNOWLEDGE.md)), and the suite tests whether that
memory helps. The test needs runs in sequence on one project:
1. A seed run fixes one bug with memory on, and records the fix.
2. A later run on a different bug in the same project runs prodproxy twice in parallel, one copy with the seed's
   memory (the `memory` arm) and one without.
3. The two copies are compared on verdict, time and cost.

Queue items q002–q004 do this on LSM-DB: the restart fix is remembered, then merge-stale and big-values are fixed with
and without that memory. Later projects in the suite get a sequence like this, ordered as their bugs would arrive in
real life.

## Now

What is running, what has finished and what comes next is kept in [`suite/STATUS.md`](../suite/STATUS.md). The bugs
and features waiting are in [`suite/BACKLOG.md`](../suite/BACKLOG.md).
