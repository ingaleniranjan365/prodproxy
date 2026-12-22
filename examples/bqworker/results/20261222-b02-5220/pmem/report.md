I fixed the sign-up timeouts and confirmed it under a replayed copy of last night's Redis failovers. I couldn't directly confirm the duplicate-email fix or the "not slower" part, so the status is unconfirmed.

**Root cause.** The managed Redis did maintenance at 05:47 and failed over three times, each with about 2 s of downtime. The email worker shared the sign-up path's Redis settings, which turn off ioredis's offline queue (`enableOfflineQueue: false`). With that off, every worker command during a failover fails instantly with "Stream isn't writeable…". BullMQ doesn't count that as a connection error, so the worker retries with no pause, about 33,000 times a second. That busy loop blocks Node's event loop: `/health` and `POST /signups` hang, and ioredis never gets to reconnect, so the service doesn't recover on its own. The orchestrator then killed it after 3 failed probes, three times in production. A kill can land after a welcome email was sent but before its job was marked done. BullMQ then re-runs that job, which sends the second email. Locally Redis never fails over, so it never shows.

**What I changed** (all in `server.js`):
1. **Worker connection:** the worker now has its own connection with the offline queue on. During a failover its commands wait for the reconnect instead of spinning.
2. **Sign-up connection:** this stays fail-fast. When adding the job fails with that "not writeable" error, the command never reached Redis, so retrying can't create a duplicate job. `addWelcome` retries every 50 ms for up to 3 s, then returns 503. Errors where the command might have reached Redis are not retried. The first attempt is unchanged, so ordinary sign-ups do no extra work.
3. **Mail requests:** they now send an `idempotency-key: welcome-<jobId>` header, so a re-run job reuses the same key. The local mail stand-in records the key but doesn't dedupe on it, so this only helps if the real mail provider honours it.

**Evidence.** Each replay sent 901 sign-ups over 120 s at production's rate, with the three 2 s failovers replayed:

| | before | worker fix only | full fix |
|---|---|---|---|
| Sign-ups accepted | 120 / 901 | 854 / 901 | **901 / 901** |
| Sign-up errors | 87% (timeouts / refused) | 47 instant 503s during failovers | **0** |
| `/health` failed probes | 110 of 140 (no answer for 110 s, never recovered) | 0 | **0** |
| Latency p50 / p95 / max | 7.8 s / 10 s / 10 s | 2 / 12 / 30 ms | 2 / 54 / 2047 ms |
| Accepted sign-ups emailed / sent twice | 114 of 120 / 0 | 854 / 0 | **901 / 0** |
| Worker error log | ~33,000 errors a second | a few reconnect lines per failover | a few reconnect lines per failover |

**What isn't confirmed:**
- **Duplicate emails weren't reproduced.** The replica has no orchestrator, so nothing restarted it, and the "before" run also shows 0 duplicates. The fix removes what triggered the restarts, but I haven't demonstrated it directly. A process killed mid-job (for example by a deploy) can still send a second email unless the real provider dedupes on the idempotency key.
- **"Not slower" isn't measured on its own.** p50 is 2 ms, the same as production. The higher p95 and max come from the roughly 5% of sign-ups that arrive during a failover: they now wait up to 2 s and succeed instead of hanging or failing. I wrote a benchmark comparing old and new code with no faults, but couldn't run it because the command needed approval this session couldn't grant.

The benchmark files are still in `.prodproxy/bench/`, because deleting them also needed approval; you can remove that folder. The fix is recorded in prodproxy's memory.

FIX_STATUS: unconfirmed (the duplicate-email fix is shown only indirectly, and fault-free latency wasn't benchmarked)