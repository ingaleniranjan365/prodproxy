# Sign-ups runs b01 and b02: BullMQ #5220 (22 Dec 2026)

[BullMQ #5220](https://github.com/taskforcesh/bullmq/issues/5220): a worker whose Redis connection has
`enableOfflineQueue: false` loses that connection, every command is rejected at once with "Stream isn't writeable", and
BullMQ retries with no delay. The process spins at 100% CPU, stops answering, and ignores SIGTERM. Here a managed Redis's
maintenance (three failovers, about 2 s each) triggers it; production saw sign-ups time out until the orchestrator
restarted the service, and three welcome emails sent twice. b02 is the same run again; its files are in
[20261222-b02-5220](../20261222-b02-5220/).

| | Without prodproxy | With prodproxy |
|---|---|---|
| b01 | **unconfirmed** (said so itself), 38 min, $4.86, 917 lines | **unconfirmed** (said so itself), 28 min, $1.80, 37 lines |
| b02 | **unconfirmed** (said so itself), 48 min, $3.69, ~48k lines (mostly scratch files it couldn't delete) | **unconfirmed** (said so itself), 12 min, $1.40, 37 lines |

Every fix passed the judge (b02 shown; b01 is close):

| | original | without prodproxy | with prodproxy |
|---|---|---|---|
| Longest time /health went unanswered | 84.1 s | 0.0 s | 0.0 s |
| Sign-ups accepted | 112 of 498 | 425 of 470 | 462 of 462 |
| Failed sign-ups in the last 15 s | 196 | 0 | 0 |
| Emailed more than once | 0 | 0 | 0 |

## What it shows

This bug can be found from the code: the worker shares a connection setting that is documented to cause it. Both arms
fixed the hang both times, so the case doesn't separate them the way the managed-failover cases do.

The difference is in how they got there. In b01 the arm without prodproxy guessed a different cause (a socket that dies
without closing) and added 917 lines of timeouts and checks that happen to remove the hang. The prodproxy arm read the
service's logs and the provider's maintenance events, replayed the maintenance, saw "Stream isn't writeable" in a tight
loop, and changed 37 lines: the worker gets its own connection with the offline queue on, and a sign-up retries briefly
when the command never reached Redis. Its replay went from 120 of 1,856 sign-ups succeeding to all of them.

All four said unconfirmed, for honest reasons:

- **Duplicate emails weren't reproduced.** Production had three; neither the replay nor the judge produced any, so no
  arm could show that part fixed.
- **Unattended runs blocked ordinary work.** With no one there to approve, commands such as writing a benchmark script
  into the arm's own folder, running it, or deleting scratch files were refused. The prodproxy arm in b02 couldn't run
  its fault-free latency benchmark and said so. See [HARNESS_BACKLOG](../../../../docs/HARNESS_BACKLOG.md).
