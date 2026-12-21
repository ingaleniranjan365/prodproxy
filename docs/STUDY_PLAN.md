# How runs are done

The goal is in [GOAL.md](GOAL.md): a harness that fixes production bugs well on its own, and real cases that show it.
That linking production to the agent helps is the starting point, not a question this plan tests. This page is how
each run is set up, so that its results can be trusted and compared: blind copies, a hidden judge, identical starting
memory for repeats. It began on 20 Dec 2026 as a plan for a comparative study; the
[changelog](#changelog) records how it changed. LSM-DB runs 1–9 and orders run 8 came before it.

## What the runs are for

- **Testing the harness.** Each run is read against the checklist in [GOAL.md](GOAL.md): did it find the signals,
  reproduce the bug, size the replay, prove the fix, report honestly, remember only what's proven, clean up, and ask
  only what's the developer's? Misses go to [HARNESS_BACKLOG.md](HARNESS_BACKLOG.md).
- **Reliability.** Each bug runs at least twice from identical memory, so a lucky run isn't mistaken for a reliable
  harness.
- **Showcases.** Real, well-known bugs, published with the ticket, the judge, every session and the fix.

## Design

- **Unit:** one bug (a case).
- **Paired, blind runs.** Each run starts both arms at the same time, on blind copies of the code, with the same
  ticket. Both arms face the same production: live, or the same recording.
- **Arms** (amended 20 Dec; see the changelog): memory is on, the way most people use Claude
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
| Open issues in widely used open-source projects | 15+ | real bugs; reproduced and fixed locally; no pull requests or comments without Niranjan's review |
| Incidents re-created from public postmortems | about 8 | multi-service cases (the Astronomy Shop) |
| Planted bugs in projects other than LSM-DB | up to 8 | one per kind: timeout, pool, size limit, retry, cache, lock, fsync |
| LSM-DB scenarios | up to 4 | the pilot's three cases, plus the 20 KB variant |
| Controls: GitHub issues fixed after June 2026, the bug visible in the code | about 12 | whether the harness stays out of the way when production isn't needed |

**Knowledge cutoff.** Bugs reported after the model's cutoff (June 2026) are preferred: the model can't have seen
them or their fixes. Older, well-known bugs (node-postgres #2112, for example) are allowed, but flagged, and the
results are also reported without them.

**A case is registered only when:**
1. the original fails its hidden judge;
2. a reference fix passes it;
3. an unchanged copy passes the judge's other checks, so noise can't fail a correct fix;
4. its ticket describes symptoms only: no issue number, no cause, no hint at the fix;
5. it's recorded in [`suite/cases.csv`](../suite/cases.csv) with status `registered` in a commit before its first
   run.

Cases aren't dropped after they run. A case that turns out invalid, for
example because the original passes its judge in a run, is reported with the reason.

## What each run reports

- **Verdict** from [`suite/verdict.py`](../suite/verdict.py): **fixed**, **not fixed**, **regressed** (the target
  passes but another check fails) or **unconfirmed** (the agent said it couldn't confirm the fix).
- **The checklist:** for prodproxy's arm, each row of [GOAL.md](GOAL.md)'s table, met or missed, with the evidence
  from the session.
- **Time, cost and size of the change,** for both arms.
- **Whether the agent's claim matched the judge.**
- **For contrast,** what plain Claude Code did with the same ticket.
- **Every run is reported,** including time-outs and misses. A run is repeated, with the failed attempt listed, only
  for an infrastructure failure: an arm that never started, crashed before its first tool call, or hit a usage limit.

## Threats to validity

- **We built the harness, the judges and some of the cases.** That's why there are open-source issues, public
  postmortems and controls, and why every judge, ticket and session is published for checking.
- **Production is simulated** on one machine: a recorded or live stand-in, with scaled timings. A real deployment
  could behave differently.
- **One model, one machine.** The result is about Claude Code with this model.
- **prodproxy sees production by design.** Part of its effect may come from the information rather than the replay.
  The stated arm measures part of that.
- **The cases from the pilot** (node-postgres #2112 and #3884, and LSM-DB's) were seen while the plan was made.
  They're flagged in the results.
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
- 21 Dec 2026: the goal changed (Niranjan). That production's evidence makes an agent's fixes more reliable is now the
  starting point, not a hypothesis. The goal is a harness that does this well without a developer watching, and real
  cases that show it ([GOAL.md](GOAL.md)). The hypotheses, statistical tests and stopping rule are retired. The run
  method stays: blind copies, hidden judge, identical memory for repeats, chains of related bugs, plain Claude Code
  alongside for contrast. Each run is now also read against the harness checklist.
