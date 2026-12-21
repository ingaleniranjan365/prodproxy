# Harness backlog: what runs showed the harness still needs

Every run tests the harness against the checklist in [GOAL.md](GOAL.md). This page lists what runs found and what
happened to each. The column on the left is the checklist row.

## Open

| Row | Found in | What happened | What the harness should do |
|---|---|---|---|
| 3, sizing the replay | [run 11](../examples/lsmdb/results/20261221-run11-memory-merge-stale/README.md) | A 120 s replay at production's rate never reached the merge, so it showed no bug. The agent found a 480 s replay at triple traffic by trial; the fresh arm rebuilt the replica 6 times. Memory carried the answer to the next task, but a first task has none | When a "before" replay shows nothing, say so plainly and suggest the next step from production: its full duration, its peak rate, its outages. Offer a long, heavy replay before the agent goes back to reading code |
| 1, finding signals | [ioredis n10, n11](../examples/rdfailover/results/20261221-n10-1907-memory/README.md) (read) | Both prodproxy agents read production's signal files straight from the shell, once each, though `collect_production_signals` had already shown them the event log. Claude Code's read setting doesn't cover shell commands | The same recorded-request query tool; and the experiments should block shell reads outside the copy too, so a blind run stays blind |
| 1, finding signals | [clickhouse-go c01, c02](../examples/chscale/results/20261221-c01-1464-memory/README.md) (read) | Both prodproxy agents tried to read the sidecar stand-in's source (`scaleproxy.py`), whose path is in the answers file, right after collecting signals; the ioredis agents tried the same with `managed.py`. Every attempt was refused by the read block | Start sidecars through a launcher whose path says nothing about the simulation, or keep the stand-in outside anything the answers file names, so a blind run doesn't depend on the refusal |
| 1, finding signals | runs 9, 11, 12 (refused), [run 10](../examples/pgidle/results/20261220-run10-2112-blind/README.md) (read) | Agents reach past the tools for the harness's workload script or production's raw request log. They want per-request detail: sizes by id, timing of misses, which ids failed | A tool that queries the recorded requests (filter by status, size, id, time window), so the evidence comes through the harness, recorded and read-only |
| 1, finding signals | [run 10](../examples/pgidle/results/20261220-run10-2112-blind/README.md) | `replica_logs` returned nothing for the "after" replay, so the agent counted errors from the replay's results instead | Find out why the log was empty after the rebuild; keep the replica's log across restarts, labelled by replay |
| 5, honest reports | [run 4](../examples/lsmdb/results/20261220-run4-big-values/README.md) | The report claimed restart fixes the judge didn't confirm | Tie every claim in the report to a replay that showed it; mark anything else as untested |
| 8, asking only what's theirs | the plain-first question ([PLAIN_FIRST.md](PLAIN_FIRST.md)) | The harness asks the developer whether to try a plain fix first. With nobody there, trials turn it off | A default for when nobody answers (go ahead with evidence), and ask only when the choice is expensive |
| 4, proving the fix | [#2112](../examples/pgidle/README.md) | The load-balancer stand-in works in user space, so it can't see TCP keepalive packets; a keepalive fix can't be proven there | Say so in the proof when a fix relies on keepalive, and offer a stand-in that can see it (packet-level, needs more setup) |

## Done

| Row | Found in | What happened | Fix |
|---|---|---|---|
| 6, remembering what's proven | [run 11](../examples/lsmdb/results/20261221-run11-memory-merge-stale/README.md) | The proof check judged only the replay named "before", which missed the bug, so a proven fix was quarantined | Any earlier replay of the old code counts; the one that shows the problem most is used (2775726) |
| 7, cleaning up | run 12, then the queue | The agent never called `stop_replica`, so the replica kept running after the session and held its port; the next two runs couldn't start | The MCP server stops every replica it started when it exits, even if the agent didn't (this commit). The queue runner also clears leftovers before each run (7333924) and no longer stops on failures (07c7081) |
