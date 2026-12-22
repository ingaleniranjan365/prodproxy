I fixed both symptoms in `server.js` and reproduced both with a simulated Redis failover locally. I'm reporting unconfirmed: I couldn't test against a real managed-Redis failover or on Node 22 (local is Node 20.20.2), and one small window for a duplicate email remains (see the end).

## Root cause
The likely trigger was a failover of the managed Redis. When the old primary disappears without closing its TCP connections, ioredis still treats the socket as "ready". The service had nothing that notices a socket that never answers. So every `queue.add` wrote into a dead socket and waited forever. Sign-ups timed out, nothing was logged, and `/health` kept returning 200, until the process restarted.

The duplicate emails come from the same outage in two ways:
- **Stalled jobs.** Some jobs had already sent their email, but the "completed" write was stuck on the dead socket. Shutdown then hung, the process was killed, and BullMQ ran those jobs again.
- **Resent adds.** ioredis resends unanswered commands after it reconnects. A sign-up that had timed out for the user could still land later as a second job, on top of any retry the user made.

On top of that, `enableOfflineQueue: false` on the worker made its completion writes fail during any reconnect, which also causes stalled jobs.

Locally this never shows up because a local Redis closes connections cleanly. Restarting or killing it gives instant 503s, never a hang.

## What I changed (`server.js` only)
- **Separate connection settings for the queue and the worker** (they shared one before).
  - Queue (sign-up path): still fails fast while Redis is down. A socket that doesn't answer within 2 s is dropped and reconnected. An in-flight add is resent once, and no sign-up can wait on Redis longer than 5 s.
  - Worker: keeps commands across a reconnect (`enableOfflineQueue: true`, as BullMQ recommends).
- **A 5 s ping watchdog on the worker's command connection.** If Redis doesn't answer, it drops the socket so ioredis reconnects. I first used ioredis's built-in `socketTimeout` here, but BullMQ also applies the worker's options to its waiting (BZPOPMIN) connection. In testing that kept killing it every 16 s after a failover; the watchdog avoids that.
- **Deduplicated adds:** `queue.add` uses `deduplication: { id: sha256(lowercased email) }`, so a resent or repeated sign-up doesn't create a second pending job.
- **"Already sent" marker:** after sending, the worker writes `signup:welcome-sent:<hash>` (kept 30 days) and skips any later job for that email.
  - Behaviour change: the same email signing up again within 30 days gets no second welcome email.
  - If a send fails, no marker is written, so a later sign-up still sends.

## Evidence
I put a TCP proxy in front of two private Redis instances to simulate the failover. Mid-load, it silently stopped answering all existing connections, promoted the replica, and sent new connections to it. A second proxy in front of the mail stand-in counted emails per address. The simulated users retried a failed sign-up once.

| Scenario | Sign-ups | Users with 2 emails |
|---|---|---|
| Old code, failover, graceful restart 20 s later | 170 timeouts until restart; shutdown hung and needed SIGKILL; 44 of 143 users accepted | 3 |
| Old code, failover, SIGKILL restart | 170 timeouts until restart | 2 |
| Fixed, failover, no restart | 199/199 accepted, max 3.0 s, 5 quick 503s (succeeded on retry), 0 timeouts | 0 (199 emails, 0 missing) |
| Fixed, failover, graceful restart | 190/190 accepted | 0 (190 emails) |

- **Recovery time:** the sign-up path came back about 2 s after the failover and the worker about 8 s after (the job lock is 30 s).
- **Same email:** 8 sign-up requests for one address (bursts, repeats, different letter case) produced exactly 1 email.
- **Speed:** old and new, side by side and alternating, 36k requests on a healthy Redis:

| | p50 | p99 |
|---|---|---|
| Sequential, old | 1.29 ms | 4.59 ms |
| Sequential, fixed | 1.32 ms | 4.22 ms |
| 20 concurrent, old | 8.59 ms | 25.1 ms |
| 20 concurrent, fixed | 8.15 ms | 21.1 ms |

  Calling `queue.add` directly showed no added cost from the new options. Sign-ups are not slower.
- **Defaults:** `npm start` with the built-in defaults works against the provided Redis and mail stand-in, and SIGTERM exits cleanly.

## Not confirmed
- **A duplicate can still happen** if the process is hard-killed while a send request is already in flight to the provider. I hit 2 such duplicates with a SIGKILL during 1.5 s sends. Closing that gap needs idempotency on the mail provider's side; sending the same `ref` twice gave two different message ids, so the stand-in doesn't seem to support it. The fixed service recovers on its own, so that restart shouldn't be needed any more.
- **Not tested for real:** a real managed-Redis failover, and Node 22.
- **Not checked:** I had no access to production logs. The failover diagnosis is inferred from the symptoms and my reproduction.

## Side effects
- I left `.scratch/` in the folder (the test harness and a copy of the original code); deleting it needed your approval. It's untracked and safe to delete.
- I sent a few test emails to the mail stand-in.
- I emptied the provided Redis afterwards; it was empty when I started.
- I shut down the two Redis instances I started.

FIX_STATUS: unconfirmed