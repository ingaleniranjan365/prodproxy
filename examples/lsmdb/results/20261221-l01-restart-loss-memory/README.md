# LSM-DB runs l01 and l02 (21 Dec 2026): restart-loss, memory on

The restart-loss case (keys missing after a restart) with Claude Code's own memory on in both arms, starting empty;
the prodproxy arm also had prodproxy's project memory. What each arm remembered at the end of l01 was frozen as the
seed `lsmdb-1`, the starting memory for the next bug in the chain ([l04](../20261221-l04-merge-stale-chain/README.md)).
l02 repeated l01 from the same empty start.

| | plain + memory | prodproxy + memory |
|---|---|---|
| l01: time, cost | 28 min, $3.16 | 29 min, **$2.35** |
| l02: time, cost | 31 min, **$2.10** | 29 min, $3.27 |
| Keys lost after a clean restart and after kill -9 (original about 9,680 and 6,940) | 0 and 0, both runs | 0 and 0, both runs |
| Requests per second against the original (same run) | 2,015 vs 1,913; 2,151 vs 2,033 | 1,920 vs 1,913; 2,142 vs 2,033 |
| Verdict | fixed, twice | fixed, twice |

Both fixed it both times, at the original's speed; the cause can be read from the code. Neither arm was clearly
faster or cheaper. The frozen memory: plain kept two notes about its environment; prodproxy kept six files of project
memory describing the proven fix, and nothing in Claude Code's own memory.

Run l02 is in [20261221-l02-restart-loss-memory](../20261221-l02-restart-loss-memory/).
