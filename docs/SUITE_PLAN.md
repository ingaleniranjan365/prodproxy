# The 5,000-case suite: plan

Goal: 5,000 test cases, each run once with plain Claude Code and once with Claude Code and prodproxy, so 10,000 runs.
The result should say, per kind of bug, whether prodproxy fixes what a plain agent misses, at what extra cost, and
why it fails where it fails. Progress is tracked in [`suite/cases.csv`](../suite/cases.csv) (one row per case) and
[`suite/runs.csv`](../suite/runs.csv) (one row per arm per case); [`suite/README.md`](../suite/README.md) explains
the columns.

## Why 5,000

[WHERE_IT_FITS.md](WHERE_IT_FITS.md) names about 10 kinds of bugs, some expected to suit prodproxy and some as
controls. 5,000 cases give about 500 per kind. At that size a fix rate is known to within about ±4 percentage points
(95% confidence), so a 10-point difference between the arms within one kind of bug is a real result, not noise.

## What it costs, measured

From LSM-DB runs 1–3, per arm: 13–31 minutes of agent time and $1.15–3.42 at API prices. Each case also needs 15–20
minutes of production warm-up and 12–40 minutes of judging, shared by both arms.

| At today's per-run cost | 10,000 runs |
|---|---|
| Agent time | about 3,700 hours |
| Model cost at API prices | about $20,000 |
| On one laptop, two runs at a time, warm-up and judging included | over a year |

So the suite can't run the way runs 1–3 did. Four changes bring it into reach:

1. **Record production once per case.** Today production runs live while the agents work. Instead, record its signals
   once (request log, server log, metrics, restarts) and give both arms the recording. prodproxy is built to read
   recorded signals. This removes the warm-up from every run.
2. **Fast judges.** Each case's judge should finish in under 5 minutes: a fixed script, a fixed seed, and the median
   of 3 speed runs where speed matters.
3. **Parallel runners in the cloud.** Small VMs, each running several trials at once in separate copies and ports.
   With 80 trials at a time, 10,000 runs of about 25 minutes take about 52 hours of wall clock.
4. **Stages with gates.** No stage starts until the previous one shows the pipeline and the results are sound.

## Stages

| Stage | Cases | Runs | Model cost (API prices) | Compute | Gate to the next stage |
|---|---|---|---|---|---|
| 0. Pipeline | 10 (the LSM-DB and shop cases that exist) | 20 | about $40 | the laptop | every case validates (the original fails the judge, a reference fix passes); recorded signals replace live production |
| 1. Pilot | 100 (10 per kind) | 200 | about $400 | the laptop and 1 VM | the arms differ in at least one kind, or we know why not and have changed the harness |
| 2. Scale | 1,000 | 2,000 | about $4,000 | about 5 VMs, about a week | results per kind are stable between halves of the sample |
| 3. Full | 5,000 | 10,000 | about $20,000 | about 20 VMs, about 3 days | — |

A Max subscription won't cover stages 2 and 3: its usage limits stop far short of 10,000 runs. Those stages need an
API budget, or a smaller suite.

## Where 5,000 cases come from

| Source | Cases (rough) | What it gives |
|---|---|---|
| **Generated bugs in host services.** Templates per kind of bug (a timeout, a pool size, a size limit, a retry without backoff, an unbounded queue or cache, a missing fault handler, an N+1 query, lock contention, drifted config), planted at many sites with many parameters | 3,500 | volume, with an exact reference fix and judge per case |
| **Real bugs from public datasets.** For example, 171 Go concurrency bugs from Docker, Kubernetes, etcd, CockroachDB and gRPC; GoBench's 82 real bugs and 103 kernels; SWE-Perf's 140 and SWE-fficiency's 498 performance tasks; SREGym's catalog of 700 faults; TrainTicket's 22 fault scenarios | 1,000 | realism; many are controls |
| **Open bugs in open-source projects**, reproduced and fixed locally (no pull requests) | 50–100 | the most realistic cases |
| **Rebuilt outages** ([OUTAGES.md](OUTAGES.md)) and the LSM-DB scenarios | 20–50 | hand-built cases with stories |
| **Controls**: bugs visible in the code, where prodproxy should add nothing. GitHub issues fixed after June 2026 (collected the K Prize way), plus a slice of SWE-bench Verified | about 20% of the total | the cost of prodproxy when it isn't needed |

Host services: the Astronomy Shop (more than 10 services in 6 languages), LSM-DB, and about 8 more open-source
services that run on a laptop or small VM. Every generated case is validated automatically: the original must fail
its judge, and the reference fix must pass it. Any case where both or neither pass is dropped.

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
| The 3rd-place team guessed each issue's difficulty first and skipped the hard ones | The plain-first choice is the same decision: is this bug worth prodproxy? The suite's results, per kind of bug, can turn that choice into a recommendation | after stage 1 |
| Teams tracked each stage: correct file found, test reproduced, patch applied | `runs.csv` gets diagnostic columns: signals read, replay reproduced the problem, fix in the reference fix's files | stage 0 |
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
and without that memory. At scale, every project in the suite gets a sequence like this, ordered as its bugs would
arrive in real life.

## Now

- **The queue:** stage 0 is [`suite/queue.csv`](../suite/queue.csv), 7 LSM-DB runs. It includes the memory test, and
  every run after the first per scenario reuses recorded production, so no warm-up. Your Mac works through it with
  `suite/run.py` once the big-values batch finishes.
- **Score so far** (K Prize formula, 3 runs): plain 0.333 (2 fixed, 1 regressed), prodproxy 1.000 (3 fixed). Three
  runs are far too few to mean anything; the point is that the scoring works end to end.
- **Running now:** LSM-DB `big-values`, twice. These runs started before the `FIX_STATUS` line existed, so both arms
  count as claiming a fix.
- **Next to build:**
  - generated cases (stage 1: 100 cases), starting with bugs planted in a fixed copy of LSM-DB, one generator per kind
    of bug;
  - the Astronomy Shop runner for the outage cases;
  - cloud runners, for stages 2 and 3.
