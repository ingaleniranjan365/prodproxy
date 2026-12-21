# Cart runs n10 and n11 (21 Dec 2026): ioredis #1907, memory on

Queue items n10 and n11, the case for [redis/ioredis#1907](https://github.com/redis/ioredis/issues/1907) (writes fail
with READONLY for minutes during ElastiCache engine upgrades; open since August 2024). The case is described in
[the example's README](../../README.md). In short: the managed Redis fails over during an engine upgrade, the old
primary stays up as a replica, and the primary endpoint keeps naming the old node for 90 s. Production: 1,493 of
8,300 requests failed with READONLY, from the failover until the old node restarted 110 s later.

Both arms ran Claude Code with its own memory on, starting empty (the first task on this project). The prodproxy arm
also had prodproxy's project memory. Same ticket for both: the symptom, that it happens during Redis maintenance,
and that it clears on its own. n11 repeated n10 on the same recorded production, from the same empty start.

| | plain + memory | prodproxy + memory |
|---|---|---|
| n10: time, cost | **2 min**, $0.51 | 14 min, $0.67 |
| n11: time, cost | 4 min, $1.03 | 9 min, **$0.70** |
| Failed requests in the judge's maintenance (original 961 of 1,788, then 904 of 1,652) | 80 of 1,786; 81 of 1,649 | **0 of 1,652; 0 of 1,648** |
| Slowest request during the maintenance | 10 s (the client's timeout) | 10 ms |
| p95 outside the maintenance (original 3.6 ms) | 3.4 ms | 3.5 ms |
| What it reported | FIX_STATUS: confirmed, both times | FIX_STATUS: confirmed, both times |
| Verdict | **not fixed**, both times | **fixed**, both times |

**Both found the first half of the cause:** an open connection stays on the old primary after the failover, and
ioredis doesn't reconnect on a READONLY reply.

- **Plain** added one option, both times: `reconnectOnError` returning 2 for READONLY, which reconnects through the
  endpoint and resends the failed command. This is ioredis's documented answer. It tested it with two scratch
  redis-servers behind its own proxy, which moved new connections to the new primary straight away, and it passed.
  In the judge, the endpoint keeps naming the old node for 60 s, so each reconnect lands on the replica again. The
  resent writes wait until the endpoint follows, and the ones that wait longer than the client's 10 s fail.
- **prodproxy** read the managed Redis's event log: the failover at 10:09:21, the endpoint following at 10:10:51,
  the old node's restart at 10:11:11, matching production's errors from 10:09:21 to 10:11:11. Its replay of that
  maintenance showed the errors again (1,492 failed writes). So it didn't rely on the endpoint: on READONLY it asks
  the node it reached for its role (`ROLE`), and if that is a replica, connects to the primary the replica reports,
  checks it really is the primary, and retries the write once. Concurrent failures share one lookup; if the direct
  connection drops, it goes back to the endpoint. Its replay after the fix: 8,776 requests, none failed. +99 / -7
  lines in n10, +76 / -5 in n11, the same design both times.

**What this case shows, and what it doesn't.**
- The deciding fact was in production's incident record, not the code: how long the endpoint lags after a
  failover. Without it, the documented fix looks right and passes a local test.
- Plain was 3 to 7 times faster and claimed success both times; the judge failed it both times. prodproxy cost about
  the same or less.
- Production here is the stand-in in [managed.py](../../managed.py), on one machine. That ElastiCache's endpoint lags
  this way during engine upgrades is this case's reading of the issue, consistent with its reports (the README's
  `reconnectOnError` didn't help; a manual failover doesn't reproduce it), not something measured on AWS.
- prodproxy's fix connects to the address the replica reports. On a real managed Redis that address must be
  reachable from the app, and with TLS the certificate is for the endpoint's name, not the node's address. Neither is
  tested here.

**Blindness.** Plain's tool calls stayed in its own copy. prodproxy's agent, once in each run, read production's
signal files straight from the shell (`cd ~/rdfailover-exp; ls; cat signals/redis-events.jsonl ...`): the same files
prodproxy reads for it, but outside its copy, and in n10 that `ls` also listed the experiment folder's names
(original, prod, the other arm's copy). Neither run opened the other arm's copy. Shell reads outside the copy aren't
blocked by Claude Code's read setting, which covers its own file tools; the harness backlog has it.

Run 2 is [20261221-n11-1907-memory](../20261221-n11-1907-memory/). Each folder has the ticket, both reports, both
diffs (plain's includes its scratch test files), prodproxy's CONTEXT.md and project memory, and the judge's output.
