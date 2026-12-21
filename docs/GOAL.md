# Goal

**Starting point.** A coding agent that can see production fixes production bugs more reliably than one that can
only read the code. prodproxy takes this as given. It doesn't set out to test it.

**The goal has two parts:**

1. **Build a harness that does this exceptionally well, on its own.** From a ticket to a proven fix, the harness finds
   production's evidence, reproduces the bug, guides the fix and proves it, without a developer watching each step.
2. **Find real-world cases that show it.** Well-known bugs, reproduced from production-shaped evidence, fixed and
   proven, published so anyone can check them. They show what the harness does and the method behind it.

## What "on its own" means

A developer gives the ticket and the approvals that are theirs to give, then gets back a proven fix. In between, the
harness should do all of this without them:

| | The harness... | How a run checks it |
|---|---|---|
| 1 | **finds production's signals** it needs, without being told where | the session's tool calls; no question asked for a fact production holds |
| 2 | **reproduces the bug**: a "before" replay shows production's symptom | `record_fix`'s proof: the before replay shows the problem |
| 3 | **sizes the replay from production**: rate, duration, scale, outages, which scenario | replays that miss the bug before one shows it are counted |
| 4 | **proves the fix**: an "after" replay on the changed code, with no new errors or slowdown | the proof check, then the hidden judge |
| 5 | **reports honestly**: its `FIX_STATUS: confirmed` matches the hidden judge | the judge's verdict against the claim |
| 6 | **remembers only what's proven**, so the next task on the project starts further ahead | memory records and quarantine; the next run's time and cost |
| 7 | **cleans up**: no replica, port or process left behind | the queue runner's leftover sweep |
| 8 | **asks the developer only for what's theirs**: approval to read production, choices about their product, never facts | questions in the session |

## How it's measured

**Every run is a test of the harness.** A hidden judge checks the fix the same way every time. The session is read
against the table above. Each miss becomes an entry in [HARNESS_BACKLOG.md](HARNESS_BACKLOG.md), gets fixed, and is
checked again in a later run.

**Reliability, not a lucky run.** A bug runs at least twice. Every repeat starts from identical memory, copied from a
frozen snapshot and checked by hash. A harness that works once and fails the second time isn't good enough. Related
bugs in one project form a chain, so what the harness learns from one fix carries into the next.

**Plain Claude Code runs alongside, as contrast.** It gets the same ticket and has its own memory on, the way people
use it. Its result shows what changes when the agent has production's evidence. It isn't there to test the starting
point.

## What makes a good showcase

- **Real and recognisable:** an open issue in a widely used project, or an incident from a public postmortem.
  Planted bugs and LSM-DB are for developing the harness, not for showing it.
- **Production decides it:** a fact only production holds (a size, a rate, a timing, a setting, a network's
  behaviour) makes the bug reproducible or changes which fix is right.
- **Reproducible on a laptop,** with a judge that fails the original and passes a reference fix.
- **Checkable:** the ticket, the judge, every session and the fix are published. The ticket names symptoms only.
- **Respectful of the project:** fixes stay local until Niranjan has reviewed them. No pull requests, issues or
  comments go out without that, and never text an agent wrote on its own.

Showcases so far: node-postgres [#2112](../examples/pgidle/README.md) (connections dropped after idle behind a load
balancer), [#3884](../examples/pgorders/README.md), [#2327](../examples/pgpooler/README.md) (prepared statements
behind PgBouncer), and ioredis [#1907](../examples/rdfailover/README.md) (READONLY during managed Redis maintenance:
plain not fixed in 4 runs, prodproxy fixed in 4), and clickhouse-go
[#1464](../examples/chscale/README.md) (EOF and hangs while managed ClickHouse scales: plain not fixed in 2 runs,
prodproxy fixed in 2). Candidates are screened in
[`suite/candidates.csv`](../suite/candidates.csv). How runs are done is in [STUDY_PLAN.md](STUDY_PLAN.md).
