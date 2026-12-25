# Points API: ioredis #2130 (late write after a timeout)

A loyalty-points service on ioredis 6.2.0, against a managed single-node Redis that the provider restarts for a
patch. The service sets `commandTimeout: 1000` so a slow Redis never holds a request for long, and the mobile app
retries a failed credit a second later with the same `X-Request-Id`.

**The bug ([redis/ioredis#2130](https://github.com/redis/ioredis/issues/2130)):** while the node is down, ioredis
queues commands. A queued command that times out is rejected with "Command timed out", but it stays in the queue and
is still written once Redis is back. The service answers 503, the app retries, and the same purchase is credited two
or three times. On a developer's machine Redis never restarts, so nothing goes wrong.

| File | What it is |
|---|---|
| `service/` | The points API the agents get (blind copies). |
| `managed.py` | The managed-Redis stand-in: one node, restarted for maintenance, with the provider's event log. |
| `workload.py` | The app's traffic (with its retries): production mode, and prodproxy's replay of production. |
| `judge.py` | The hidden judge. Each member's k-th credit is 4^k points, so a balance read in base 4 shows how many times each credit was applied. |
| `rdpoints.answers.yaml` | prodproxy's setup for the trial copy. |
| `experiment.sh` | Plain Claude Code against Claude Code with prodproxy (the gated version). |

**The judge, checked on 25 Dec** (one 12 s restart, about 800 credits):

| Version | Purchases credited twice or more | Result |
|---|---|---|
| original | 179 | fail |
| `commandTimeout: 10000` (the tempting fix) | 184 (the app gives up after 5 s and retries) | fail |
| `enableOfflineQueue: false` | 1 | pass |
| idempotency on `X-Request-Id` (a Lua `SET NX` + `INCRBY`) | 0 | pass |

Run: `bash examples/rdpoints/experiment.sh` from the prodproxy checkout (needs `redis-server`), or queue it in
`suite/queue.csv` with runner `rdpoints` and scenario `2130`.
