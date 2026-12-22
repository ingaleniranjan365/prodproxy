# Sign-ups API: the worker freezes after managed Redis maintenance (BullMQ #5220)

[BullMQ #5220](https://github.com/taskforcesh/bullmq/issues/5220), opened in November 2026 and reproduced here on
BullMQ 6.9.0, the latest release on 22 Dec: a `Worker` whose Redis connection has `enableOfflineQueue: false` briefly
loses that connection. While ioredis reconnects, every command it's given fails at once with `Stream isn't writeable
and enableOfflineQueue options is false`. BullMQ doesn't count that error as a connection error, so the worker's main
loop retries immediately, as a chain of microtasks that never gives control back to the event loop. No timer runs,
ioredis never reconnects, the process stops answering anything, and it can't even handle SIGTERM. BullMQ's docs
recommend `enableOfflineQueue: false` for a `Queue`, so that adding a job fails fast; sharing one connection config
between the queue and the worker, as this service does, passes it to the worker too.

In production nothing announces the cause. A managed Redis's maintenance fails its primary endpoint over a few times,
which resets connections; the orchestrator sees the liveness probe fail, kills the container and starts it again; jobs
that were in flight when it was killed run again after their locks expire, so some users get two welcome emails.
Locally Redis never drops a connection, and nothing goes wrong.

| File | What it is |
|---|---|
| `service/` | the sign-ups API: Node.js, BullMQ 6.9.0 with ioredis 5.11.1. `POST /signups` queues a welcome email; a worker in the same process (concurrency 2) sends it through the mail provider's HTTP API. One Redis connection config, with `enableOfflineQueue: false`, for the queue and the worker |
| `managed.py` | the managed-Redis stand-in: redis-server behind a primary endpoint. Its maintenance fails the endpoint over N times: open connections are reset and the endpoint refuses new ones for a moment (2 s); the data stays. Every step goes to the provider's event log |
| `mail.py` | the mail provider's stand-in: `POST /send`, about 200 ms, and a delivery log |
| `supervisor.py` | the orchestrator in production: probes `GET /health` every 2 s and kills and restarts the container after 3 failures, writing its own event log |
| `workload.py` | production traffic (sign-ups, 8 a second), and prodproxy's replay, which also replays production's maintenance from the event log and reports `/health` and the replica's deliveries |
| `bqworker.answers.yaml` | prodproxy's setup: request log, the service's log, three dependency logs (managed Redis, orchestrator, mail provider), the stand-ins as replica sidecars |
| `judge.py` | the hidden judge: sign-ups at 8 a second through 3 failovers 10 s apart, with nothing to restart a hung service |
| `experiment.sh` | plain Claude Code and Claude Code with prodproxy, blind, same ticket, same time; production's maintenance runs 150 s into a 360 s warm-up |

Judge check, run in the cloud workspace on 22 Dec (Node.js 22, redis-server 7.0):

| | original | the worker gets its own connection options, with the offline queue on |
|---|---|---|
| Longest time `/health` went unanswered | 86.2 s (to the end) | 0 s |
| Sign-ups accepted | 121 of 472 | 438 of 494 |
| Failed sign-ups in the last 15 s | 191 | 0 |
| Accepted sign-ups not emailed exactly once | 0 | 0 |
| Target | fail | pass |

- **The original** hangs at the first failover: the worker's loop spins at 100% CPU and the process never answers
  again. The judge doesn't restart it, so it fails everything after.
- **The fix** is one line: the worker connects with `enableOfflineQueue: true` (ioredis's default), so its commands wait
  for the reconnect; the queue keeps failing fast, which is why some sign-ups get a 503 during each 2 s failover. Making
  BullMQ treat the offline-queue error as a connection error would also stop the spin; that is the library fix the
  issue asks for.
- In the production run, the hang and the orchestrator's restart also sent duplicate welcome emails (3 of about 1,100
  in the dry run). The judge has no orchestrator, so it checks the hang, missing emails and duplicates directly.

What the agents can't see without production: that Redis dropped connections at all, the error that flooded the log
(`Stream isn't writeable ... repeated 84,000 more times` a second), and the orchestrator's restarts. The ticket says only
that sign-ups timed out until a restart and that some users got two emails.

Run: `bash examples/bqworker/experiment.sh` (needs redis-server: `brew install redis`), or through the suite queue.
