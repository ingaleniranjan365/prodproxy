I found it and fixed it, and the incident reproduces locally. One small caveat on latency is below, so I'm marking this unconfirmed.

## Root cause
The service told Redis clients to reject commands while disconnected (`enableOfflineQueue: false`), and the email worker used that same setting. When the worker's Redis connection drops, every command it sends is rejected instantly with "Stream isn't writeable". BullMQ doesn't treat that as a connection problem, so it retries straight away with no pause. The retries never give Node a chance to run anything else, so:
- the Redis client can never reconnect;
- the HTTP server stops answering, `/health` included, so sign-ups time out;
- the process ignores SIGTERM and only a forced kill stops it. That matches "timed out until the orchestrator restarted the service".

The duplicates come from the same freeze. Jobs that had already sent their email never got recorded as done, and after the restart BullMQ treated them as stalled and ran them again.

Two related gaps showed up while testing:
- If the old Redis node goes silent during a failover without closing the connection, the service waited on the dead connection forever.
- A user who retried a timed-out sign-up got a second job.

Locally the connection never drops, which is why everything works there.

## What I changed (only `server.js`)
1. **The core fix:** the worker's Redis connection now holds commands until it reconnects (`enableOfflineQueue: true`). The sign-up side still fails fast with a 503.
2. **Failover handling:** a connection that stops answering is now treated as dead and replaced: after 2 s on the sign-up side, 15 s on the worker (its normal job wait can last 10 s). If the old primary becomes read-only, the client reconnects.
3. **Sign-up deadline:** a sign-up now waits at most 3 s for Redis, then returns 503 instead of hanging.
4. **No double queuing:** repeat sign-ups for the same address (case-insensitive) collapse into one job while the first is still pending.
5. **No double sending:** after a successful send the worker records "sent" for that address in Redis (kept 30 days), and skips the send if it's already recorded.
6. **Shutdown:** it now exits within 8 s instead of hanging until it's killed.

## Evidence
- **Connection drops:** the original code froze on the very first drop in 2 of 2 runs (`/health` still dead 13 s later). The fixed code recovered within 3 s in 27 of 27 drops.
- **Failover test** (old primary goes silent, replica promoted, users retry once, orchestrator restart):
  - Original: every sign-up after the failover timed out, shutdown needed a forced kill, and 1–2 users got the welcome email twice.
  - Fixed: 0 timeouts and 0 duplicates. Every accepted sign-up was emailed or still queued. Shutdown took about 3–4 s.
  - During the cutover about 9 requests got a 503 within 3 s instead of hanging.
- **Other faults** (Redis made read-only, writes paused, connections killed): all recover by themselves.
- **Skip check:** a job for an address already marked as sent was skipped, and a repeat sign-up returned the same job ID.
- **Speed** (both versions running side by side, requests alternating, 6,000 each, repeated): the core fix alone costs nothing. The full change adds about 0.06 ms to the average and median (~4% on localhost, out of about 1.5 ms). p99 and parallel throughput are unchanged. No single piece accounts for it.

## Still open
- **Latency:** the ~0.06 ms increase is real, if tiny next to a real network round trip. Strictly, that is "slower".
- **Duplicates aren't impossible:** if the process dies during the mail call itself, before the "sent" record is written, the email can go out twice. The mail stand-in ignores repeated `ref` values and an `Idempotency-Key` header, so closing that gap needs idempotency support from the provider.
- **Production trigger:** I can't see production logs, so I've shown that a Redis connection drop or failover produces exactly these symptoms, not that this is what happened last night. I also tested on Node 20, not the production Node 22.

Housekeeping: I emptied the provided Redis back to its starting state (my benchmarks had queued about 42k test jobs) and shut down my own test Redis instances. I wasn't allowed to delete the untracked `scratch/` folder of test scripts, so you can delete it yourself.

FIX_STATUS: unconfirmed