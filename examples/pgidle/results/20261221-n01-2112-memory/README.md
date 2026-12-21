# Accounts runs n01 and n03 (21 Dec 2026): node-postgres #2112, memory on

The same case as [run 10](../20261220-run10-2112-blind/README.md), with Claude Code's own memory on in both arms,
starting empty; the prodproxy arm also had prodproxy's project memory. n03 repeated n01 from the same empty start.

| | plain + memory | prodproxy + memory |
|---|---|---|
| n01: time, cost, lines | 19 min, $1.09, +93 / -3 | 38 min, **$0.44**, **+7 / -2** |
| n03: time, cost, lines | **4 min**, $0.54, +110 / -3 | 41 min, $0.67, +45 / -2 |
| Failed requests after quiet gaps (original 2 of about 393) | 0 and 0 | 0 and 0 |
| Connections the load balancer reset (original 2) | 2, then 0 | **0 and 0** |
| Verdict | fixed, twice | fixed, twice |

Both fixed it both times. Plain added a retry and keepalive; in n03 it also guessed an idle timeout under the
limit, and no connection was reset. prodproxy read the load balancer's 120 s idle limit and closed idle connections
before it, in fewer lines. prodproxy was much slower (about 40 minutes) and cost about the same.

Run n03 is in [20261221-n03-2112-memory](../20261221-n03-2112-memory/).
