# Backlog

What to test and what to build, highest priority first. Add a row whenever a new kind of bug, an open bug or an idea
turns up. Move it when it changes state: a case goes to [`cases.csv`](cases.csv) once it is built and its judge has
validated it (the original fails, a reference fix passes). It then goes to [`queue.csv`](queue.csv) to be run.
Results land in [`runs.csv`](runs.csv). Where things stand right now is in [STATUS.md](STATUS.md).

Priority: **P1** next up · **P2** soon · **P3** later. A case's priority comes from how likely prodproxy is to make a
difference ([WHERE_IT_FITS.md](../docs/WHERE_IT_FITS.md)): a trigger outside the code, a tempting code-only fix, and
only a replay to tell them apart.

## Bugs to test

| Priority | Bug | Kind | Source | Trigger outside the code | State | What it needs |
|---|---|---|---|---|---|---|
| P1 | LSM-DB `big-values`: big values acknowledged, then lost | input size | hand-built | yes: value sizes only production has | runs 4 and 5 done: plain not fixed then fixed (a guess), prodproxy fixed both times | more repeats when the queue allows |
| P1 | LSM-DB `restart-loss`, `merge-stale`: repeats on recorded production, and the memory test | durability, concurrency | hand-built | partly | queued (q001–q007) | nothing |
| P1 | node-postgres #3884, as an orders API: orders answered 503 get committed anyway ([case](../examples/pgorders/README.md)) | timeouts | open GitHub issue | yes: the warehouse API's latency in production (1.25 s against 30 ms locally) | case, judge and Mac harness built; dry-run end to end; queued as q008 | PostgreSQL on the Mac: the Astronomy Shop's image in Podman (the harness checks) |
| P1 | asyncpg #1414: callers hang 40–60 s past a 5 s timeout when the database vanishes | timeouts | open GitHub issue | yes: the database disappearing mid-query | fix and repro ready (cloud workspace, `oss-bugs/`) | a runner: Postgres outage replayed; judge measures worst-case call latency |
| P2 | Planted bugs in a fixed copy of LSM-DB, about 5 per kind (size limits, pool and thread settings, timeouts, unbounded caches, lock contention, missing fsync) | several | generated | mostly yes | not built | a fixed LSM-DB base (the arms' fixes from runs 1–5), then one generator per kind |
| P2 | Astronomy Shop `payment-redos`: a regex slow on inputs only production sees | input-driven CPU | rebuilt outage (Cloudflare 2019) | yes | built (fork branch `prodproxy-demo-payment`) | a shop runner (the shop under Podman on the Mac, about 8 GB of memory) |
| P2 | Shop `quote-retry-storm` | retry storm | rebuilt outage (AWS DynamoDB 2015) | yes | spec in [OUTAGES.md](../docs/OUTAGES.md) | build, then the shop runner |
| P2 | Shop `catalog-pool-clobber` | configuration | rebuilt outage (GitLab 2021) | yes | spec | build, then the shop runner |
| P3 | Shop `catalog-blank-price`, `recommendation-feature-file`, `checkout-stale-flag`, `cart-self-heal-loop` | bad data, config, flags | rebuilt outages | yes | specs | build, then the shop runner |
| P3 | More open bugs from GitHub, filed after June 2026 (Opus 5.5's knowledge cutoff), in timeout, pool, size and retry code | several | open GitHub issues | often | about 10 candidates already had PRs, so they were skipped | a search pass every few weeks; no PRs or comments ever posted |
| P3 | Controls: bugs visible in the code (post-cutoff GitHub issues with tests) | logic | GitHub | no | not built | a small runner per repo; measures what prodproxy costs when it isn't needed |

## Features to build

| Priority | Feature | Why | State |
|---|---|---|---|
| done | **A license**: Apache 2.0 (`LICENSE`, `NOTICE`), chosen for easy adoption: permissive, with a patent grant | The repo had none, so nobody could legally reuse or improve it | done 20 Dec |
| P1 | **Claude Code plugin: the fastest route to adoption.** Package prodproxy as a plugin (`.claude-plugin/plugin.json` plus a marketplace file): the MCP server run with `uvx` from GitHub, the playbook and plain-first choice as a skill, a setup command for `discover_project`. Then (1) the repo serves as its own marketplace, installable with `/plugin marketplace add ingaleniranjan365/prodproxy`, no approval needed; (2) submit to Anthropic's directory (any paid plan) and community marketplace (Console form) | Installing in two commands, instead of cloning and configuring, is what gets people to try it. A listed plugin backed by honest experiment results is also a visible credential | not started |
| P2 | **Without production's observability** ([design](../docs/WITHOUT_PRODUCTION.md)): a "stated facts" answers mode for projects with no observability, or teams that won't share it; otel-attach gives the replica its observability | Adoption: many projects have none, and many teams won't connect a tool to production | built 20 Dec |
| P2 | Third experiment arm, **prodproxy with stated facts only**, first on big-values and the orders case | Separates the value of the replica-and-replay loop from the value of production's data | built; queued as q009 (big-values) and q010 (orders) |
| P1 | Publish results after each queue run: `suite/merge_runs.py`, then update STATUS.md | keeps the repo the source of truth between sessions | manual for now |
| P2 | Generated-case framework: a fixed LSM-DB base, bug planters per kind, automatic validation | the only way to 100 cases on one laptop | not started |
| P2 | Runner for open-source cases with a database (Postgres in a container, latency and outages injected) | node-postgres and asyncpg cases | not started |
| P2 | Shop runner in the queue (`examples/otel-demo/experiment/run.sh` exists, not wired to `suite/run.py`) | shop outage cases | not started |
| P2 | Flag fixes claimed without a failing "before" replay, in `compare_with_production` | reproduce-first exists in the playbook, but nothing enforces it | not started |
| P3 | Memory test analysis: does the `memory` arm save time or avoid wrong fixes? | tests the project memory idea | waits for q003–q004 |
| P3 | Staging as a stand-in for production, offered as an option | asked for earlier, parked | parked |
| P3 | A page comparing related tools (for example Monoscope, OpenTrace), each claim checked against its source | honest positioning: a vendor-neutral, permissively licensed harness | not started |
