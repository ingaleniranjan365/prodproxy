# SWE-rebench control

The main suite measures bugs whose trigger only shows in production. This control asks the other question a reviewer
will ask: on ordinary bugs, the kind SWE-bench and the K Prize use, does having prodproxy installed get in the way?

- **Tasks:** the [SWE-rebench July 2026 split](https://hub.harborframework.com/datasets/ibragim-badertdinov/swe-rebench-07-2026)
  (111 tasks), issues opened after the model's training cutoff, like the K Prize's test set. `t01` to `t20` are the
  first 20 in a fixed shuffled order (`suite/swerebench.sh`), so every machine picks the same ones.
- **Arms:** Claude Code alone, and Claude Code with prodproxy's MCP server installed from PyPI, as a user would have
  it. The task's text is the prompt for both. The prodproxy arm also gets: *"Use prodproxy (MCP tools) to reproduce
  the issue and prove your fix. It is set up for this project; its tools can take a minute to appear."* These tasks
  have no production or staging signals, so prodproxy works from local evidence: otel-attach's detection, a scenario
  the agent writes from the issue, and OpenTelemetry attached to the local run (see docs/WITHOUT_PRODUCTION.md).
  prodproxy comes from a pinned commit on GitHub (`PRODPROXY_REF`). The first runs (to `20261223-0629-t17`) gave the
  prodproxy arm no note at all and the agent never called prodproxy; they don't count and are being rerun.
- **Time limit:** both arms get the same agent time limit, twice the task's own (usually 100 minutes instead of 50),
  from 23 Dec 2026 12:30 (`AGENT_TIME_X`). A fix that is proven takes longer than one that isn't; the limit leaves
  room for that, and minutes and cost per arm are in every result.
- **Grading:** [Harbor](https://github.com/harbor-framework/harbor) runs each arm in the task's container under
  Podman, then its verifier runs the task's own tests. A run that changes no file is a skip (unconfirmed), as in the
  K Prize. Scored on its own line by `suite/verdict.py --score`, never mixed into the main score. A task where the
  prodproxy arm never called prodproxy is left out of the score, both arms, as in the main suite.
- **One-time setup on the machine that runs it:** `podman machine start`, `podman compose` (or `podman-compose`), and a
  Claude Code token from `claude setup-token` saved in `~/.config/prodproxy/claude-oauth-token` (mode 600). It uses
  the Claude subscription, not an API key. The script scrubs the token from every result file.

## Results so far, and what changed because of them (24 Dec 2026)

- **First 20, in shuffled order** (mostly single-component bugs; 11 with valid runs): plain fixed 6, prodproxy 5.
- **12 chosen for flows across components:** 8 each.
  - prodproxy won the two client-server or server-and-agent bugs (hermes-desktop, woodpecker-ci).
  - It lost the Pulsar dedup race and the vinext header bug.
- **Cost:** prodproxy cost more on every task (1.1 to 3.5 times).

So prodproxy working from local evidence doesn't fix more of these bugs. Two changes follow:

1. **A gate (`assess_fit`).** The agent judges the bug after reading the code, then signals decide the mode. A
   keyword rule over the issue text was tried first and couldn't tell prodproxy's wins from its losses.
2. **Reliability checks for the bugs that do go through the loop:**
   - the project's own tests before and after (`run_project_tests`; a regression means the fix isn't proven);
   - the agent names the user-facing flow and the scenario covers it end to end.

## Fair comparison: retries

One plain run against one prodproxy run undercounts plain's real cost on hard bugs. A developer whose fix fails tries
again. The arms are:

- **`plain3`:** plain Claude Code with up to three attempts. After a failed attempt, the next one is told only: *"an
  earlier attempt at this issue was submitted and did not pass the issue's tests. Try again."* It isn't told which
  tests or why. Each attempt starts from a clean checkout, because a Harbor run can't continue a session. Time and
  cost add up over every attempt; the result is the last attempt's.
- **`forced`:** the current prodproxy (`AVAILABLE_REF`), told to use it, with the gate off.
- **`available`:** the current prodproxy with the gate on and no instruction. The agent decides.

The measures are:
1. fixed or not;
2. attempts needed;
3. total minutes and cost to a correct fix, or to giving up.

## Tuning the gate

The plan is to try many variants cheaply and keep the best on bugs it never saw.

1. **Labels.** Each bug where both arms ran is labelled "prodproxy helped", "hurt" or "no difference". That covers the
   SWE-rebench runs and the main suite's production cases (LSM-DB, the Postgres pool and failover cases, Redis
   failover, ClickHouse and others), where it is known to help. Plain code bugs planted in those same services test
   that the gate judges the bug, not the presence of signals.
2. **Decide only.** For each candidate, the agent reads the issue and code, calls `assess_fit`, and stops. That costs
   cents per bug. The candidates:
   - the checklist in a few wordings;
   - checklist plus signals;
   - normal fix first, escalating on failure.
3. **Score, accuracy first.** The main score is recall on "helped" (never skip a bug prodproxy would have fixed). The
   second is how many others it skips. Tune on half the bugs and report on the other half.
4. **End to end.** The best gate goes in the `available` arm against `plain3`.
