# Study plan: does prodproxy help coding agents fix production bugs?

This plan is registered before the study's runs, so that the cases, judges, analysis and stopping rule can't be
chosen after seeing results. It was committed on 20 Dec 2026; its first commit is the registration. Any later change
goes in the [changelog](#changelog) at the bottom, with its date and reason. LSM-DB runs 1–9 and orders run 8 came
before this plan. They are a **pilot**: they shaped the plan, and they're reported separately, not counted in the
study.

## Questions

- **H1, the main one.** Some bugs are triggered by production: by its traffic shape, data, dependency latency,
  network or restarts, in a way the code alone doesn't reveal. On these, does an agent with prodproxy produce a fix
  that holds more often than the same agent without it?
- **H2, controls.** On bugs whose cause can be read in the code, is there no real difference in how often the fix
  holds? There, prodproxy should cost more time.
- **H3, regressions.** Does an agent with prodproxy ship fewer fixes that break something else, such as speed or
  other behaviour, while fixing the target?

Secondary measures, reported but not tested:
- wall time and cost;
- size of the change;
- **calibration**: how often an agent's claim (`FIX_STATUS: confirmed`) matches the judge;
- **fix quality** (exploratory): whether a fix removes the cause or masks the symptom. For example, a retry that
  hides dropped connections, against a pool setting that stops them.

## Design

- **Unit:** one bug (a case).
- **Paired, blind runs.** Each run starts both arms at the same time, on blind copies of the code, with the same
  ticket. Both arms face the same production: live, or the same recording.
- **Arms** (amended 20 Dec, before any study run; see the changelog): memory is on, the way most people use Claude
  Code.
  - **plainmem:** Claude Code alone, with its own auto memory on.
  - **pmem:** Claude Code with prodproxy's MCP tools, with auto memory and prodproxy's project memory on.
  - Each arm's memory lives in its trial folder, never in the user's own `~/.claude`.
  - A third arm, **stated** (prodproxy with only the facts a team would state, no production signals), runs on a
    subset of production-triggered bugs, to see how much of the effect comes from production's data.
- **Fixed settings:**
  - model `claude-opus-5-5`;
  - 75 minutes and 250 turns per arm;
  - one machine;
- **Memory and starting state:**
  - **Repeats of one bug start from an identical state.** Each arm's memory is copied from a frozen, read-only
    snapshot (a seed) into a fresh trial folder. A copy of what each arm actually started with is kept, and the run
    counts only if its hash matches the seed's. So run 2 can't learn from run 1.
  - **Related bugs build on each other.** In a project with several bugs, the bugs form a chain: the first starts
    empty, and what each arm remembers at the end of its first run is frozen as the seed for the next bug. Each arm
    carries its own memory forward, never the other arm's.
  - **The first task on a project starts empty** (most open-source cases: one bug per project).
- **Repeats:** every bug runs **twice**. A bug runs a **third time** if, in either arm, its two verdicts disagree
  (fixed once and not once). That rule is fixed here, before any results.

## Cases

**Target:** 40 bugs. About 28 are production-triggered and about 12 are controls. Whether a bug is
production-triggered is decided when it's registered, by this test: does knowing a fact about production (a number,
a distribution, a timing, a setting) change which fix is correct, or make the bug reproducible at all? If yes, it's
production-triggered. If the code alone fixes it, it's a control.

| Source | Bugs (rough) | Notes |
|---|---|---|
| Open issues in widely used open-source projects | 15+ | real bugs; reproduced and fixed locally; no pull requests or comments while the study runs |
| Incidents re-created from public postmortems | about 8 | multi-service cases (the Astronomy Shop) |
| Planted bugs in projects other than LSM-DB | up to 8 | one per kind: timeout, pool, size limit, retry, cache, lock, fsync |
| LSM-DB scenarios | up to 4 | the pilot's three cases, plus the 20 KB variant |
| Controls: GitHub issues fixed after June 2026, the bug visible in the code | about 12 | what prodproxy costs when it isn't needed |

**Knowledge cutoff.** Bugs reported after the model's cutoff (June 2026) are preferred: the model can't have seen
them or their fixes. Older, well-known bugs (node-postgres #2112, for example) are allowed, but flagged, and the
results are also reported without them.

**A case is registered only when:**
1. the original fails its hidden judge;
2. a reference fix passes it;
3. an unchanged copy passes the judge's other checks, so noise can't fail a correct fix;
4. its ticket describes symptoms only: no issue number, no cause, no hint at the fix;
5. it's recorded in [`suite/cases.csv`](../suite/cases.csv) with status `registered` in a commit before its first
   study run.

The registered list is the study's list. Cases aren't dropped after they run. A case that turns out invalid, for
example because the original passes its judge in a run, is reported with the reason.

## Outcome and analysis

- **Verdict.** Each arm of each run gets a verdict from [`suite/verdict.py`](../suite/verdict.py): **fixed**,
  **not fixed**, **regressed** (the target passes but another check fails) or **unconfirmed** (the agent itself said
  it couldn't confirm the fix). The primary outcome is **fixed** against anything else.
- **Per bug, per arm:** the majority verdict over its runs (2 or 3), and its fix rate.
- **H1:** an exact McNemar test on the per-bug majority outcome, over production-triggered bugs, one-sided at
  α = 0.05. The effect is reported as the difference in fix rate, with a 95% interval bootstrapped over bugs.
- **H2:** the same comparison on controls, two-sided. A non-significant result is reported as "no difference found",
  not as equivalence.
- **H3:** the share of each arm's fixes that are **regressed**, compared in the same paired way.
- Also reported: the Konwinski Prize score per arm, `(fixed − wrong − unconfirmed/10000) / total`.
- **Every run is reported.** A run is repeated, and the failed attempt listed, only for an **infrastructure
  failure**: an arm that never started, crashed before its first tool call, or hit a usage limit. Everything else
  counts, including time-outs.

**Power, roughly.** With 28 production-triggered bugs, if 10 are discordant (one arm fixes, the other doesn't) and 9
of those favour one arm, the exact test gives p ≈ 0.01. If the discordant bugs split evenly, nothing is claimed.

## Stopping

The study stops when all 40 registered bugs have their runs. Results are published as they come in, but conclusions
are drawn only at the end. No case is added or dropped because of how the arms are doing.

## Threats to validity

- **We built the harness, the judges and some of the cases.** That's why there are open-source issues, public
  postmortems and controls, and why every judge, ticket and session is published for checking.
- **Production is simulated** on one machine: a recorded or live stand-in, with scaled timings. A real deployment
  could behave differently.
- **One model, one machine.** The result is about Claude Code with this model.
- **prodproxy sees production by design.** Part of its effect may come from the information rather than the replay.
  The stated arm measures part of that.
- **The cases from the pilot** (node-postgres #2112 and #3884, and LSM-DB's) were seen while the plan was made.
  They're flagged in the results, and the study's conclusions are also reported without them.
- **The judges have limits**, written into each case. For example, #2112's load-balancer stand-in can't see TCP
  keepalive packets, so a fix that relies on keepalive alone is checked by hand.

## Timeline

About 95 runs at about 2 hours each is roughly 8 days of the queue, if usage limits allow. Preparing cases (finding
bugs, building and validating judges) is the slower part, at roughly half a day per open-source bug. Candidate bugs
are screened in [`suite/candidates.csv`](../suite/candidates.csv) before they're built.

## Release

The harness, cases, judges, tickets, every agent's session (with local paths removed) and the analysis script, all in
this repository under Apache 2.0.

## Changelog

- 20 Dec 2026: registered.
- 20 Dec 2026, before any study run: the main arms are now **plainmem** and **pmem**, with memory on, instead of
  plain and prodproxy with memory off. Reason: that is how most people use Claude Code, so it's the comparison that
  matters. Repeats start from identical frozen memory; related bugs in one project form a chain. The runs with
  memory off (pilot runs 1–10) stay as the pilot.
