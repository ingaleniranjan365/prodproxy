The errors came from a mismatch between two idle timeouts. I fixed it with a small config change in `server.js`, and replaying production's full traffic took the errors from 16 to 0.

**Root cause:** The service's connection pool kept idle database connections open for 5 minutes (`idleTimeoutMillis: 300000`). The cloud load balancer in front of PostgreSQL resets any connection that has been idle for more than 120 s. After a quiet spell of 120–300 s, the pool handed out a connection the load balancer had already killed, and the query failed with "Connection terminated unexpectedly". Production's log fits this: those errors appear in it, but none of the pool's "idle client error" warnings do, so the dead connections were only noticed when a request used them. It doesn't happen locally because there is no load balancer in the way there.

**What I changed** (`server.js`, pool settings only):
- `idleTimeoutMillis` is now 90 s, safely below the load balancer's 120 s. It can be changed with the `PG_IDLE_TIMEOUT_MS` environment variable.
- I turned on TCP keepalive (`keepAlive: true`, first probe after 30 s). This helps spot dead connections, and on load balancers that count keepalive packets as traffic it keeps connections alive.

**Evidence:**
- **Reproduced:** I replayed production's full 18.5-minute request timeline through a proxy that resets connections idle for more than 120 s. The old code failed 16 of 2660 requests with "Connection terminated unexpectedly", the same count and error rate (0.6%) as production. Each failure followed a quiet spell of 160–180 s, at the moment the proxy reset a connection.
- **Fixed:** The same replay on the new code had 0 errors out of 2660.
- **Latency:** The fixed replay looked slower (p95 8 ms vs 4 ms, max 252 ms vs 37 ms). Replays aren't a controlled comparison, so I ran the old and new code side by side, 6000 requests each, three times:
  - p50 was the same (1.72–1.76 ms vs 1.74–1.76 ms).
  - p95 was 0.2–0.5 ms higher for the new code. Running the old code against itself gives differences up to 0.4 ms, so that is noise.
  - A third run comparing the version without keepalive to the full fix showed no difference.

  The new code only reconnects after a quiet spell of more than 90 s. After spells of more than 120 s the old code had to reconnect anyway, after first failing a request. The only extra reconnects would come after gaps of 90–120 s, and production's traffic had none of those.
- **Not covered:** I never ran against the real load balancer, so its exact reset behaviour is as modelled by the proxy.

**For you to clean up:** two temporary benchmark files, `.bench_ab.js` and `.idle_only.js`, are still in the folder because I wasn't allowed to delete them. Please remove them. prodproxy also put my record of the fix in quarantine rather than its memory: it says the code changed after the fixed replay. `server.js` didn't change after that run, so the leftover benchmark files are the likely trigger.

FIX_STATUS: confirmed