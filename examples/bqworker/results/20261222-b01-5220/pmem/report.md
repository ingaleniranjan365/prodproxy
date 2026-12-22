The hang is fixed and proven on the replica, but I'm marking this unconfirmed: the double welcome emails never showed up in the replica, even with the original code, so my evidence that they're fixed is indirect.

**Root cause.** The BullMQ worker used the same Redis settings as the HTTP side, including `enableOfflineQueue: false`. During last night's managed-Redis maintenance (three failovers about 20 s apart, 2 s each), every Redis command was refused instantly while the connection was being rebuilt. BullMQ doesn't treat that error ("Stream isn't writeable…") as a connection problem, so the worker retried immediately with no pause, about 35,000 times a second (production's log shows the same rate). That loop froze the whole Node process:
- sign-ups and `/health` stopped answering;
- the Redis client never got a chance to reconnect, so the process stayed stuck even after Redis was back;
- the orchestrator killed it, and jobs that were mid-send were picked up again after the restart, which is where the second emails came from.

It only shows up when Redis fails over, which is why everything works locally.

**What I changed (`server.js` only):**
1. **Worker connection:** the worker now has its own Redis connection that waits for the reconnect instead of failing instantly. The HTTP side still fails fast.
2. **Sign-up retry:** `queue.add` retries for up to 5 s, every 100 ms, but only on the "Stream isn't writeable" error. That error means the command never reached Redis, so retrying can't create a duplicate job. Without this, 46 of 1,856 sign-ups (2.5%) got a quick 503 during each 2 s switchover.
3. **Idempotency key:** the mail request now carries `welcome-<jobId>` as a header and a body field. The local mail stand-in records the key but doesn't deduplicate on it, so this helps only if the real provider honours it.

**Evidence.** Same production-shaped replay, 240 s, with the three failovers replayed:

| | Original code | Fixed code |
|---|---|---|
| Sign-ups failed | 93.5% | 0 of 1,856 |
| Latency (median / p95) | 7.8 s / 10 s | 2 ms / 10–12 ms |
| `/health` | unanswered for 230 s | 0 of 483 probes failed |
| Emails | — | all 1,856 sent, none missing, none twice |

The fixed result came out the same on two runs of the final code.

**Sign-up speed.** Without any failover, the original and the fix match on the local Redis, 3,000 requests each, run alternately:

| | p50 | p95 |
|---|---|---|
| Original | 1.75 / 1.82 ms | 3.71 / 3.84 ms |
| Fix | 1.76 / 1.74 ms | 3.64 / 3.56 ms |

The replay's 10–12 ms p95 is overhead from the test harness, not the code. The one trade-off is that a sign-up arriving during a switchover now waits up to about 2 s and succeeds, instead of failing (before the fix it hung for 10 s).

**What isn't proven:**
- The replica has no orchestrator killing the process, so even the original code sent zero duplicates there. The fix removes what triggered the duplicates (the hang, then the kill mid-send), but I couldn't reproduce or test the duplicates themselves.
- BullMQ can still run a job twice if the process is hard-killed for other reasons, like a deploy or running out of memory. Only the idempotency key covers that, and it works only if your mail provider deduplicates on it. Please check the provider's docs for the exact field name.

**Housekeeping:** I couldn't delete a scratch benchmark folder (it needed approval): `rm -r .prodproxy/bench`. `node_modules/` is also untracked with no `.gitignore`. I haven't committed anything.

FIX_STATUS: unconfirmed