Orders now come back by themselves once the database endpoint points at the new writer, with no restart needed. But writes still fail for about 45 seconds after each failover, and the app can't fix that window (explained below).

**Root cause**
During maintenance the provider makes the reader the new writer, and the old writer comes back as a reader. The service's connection pool keeps its open connections to that old instance. At production traffic they never sit idle long enough to be closed, and nothing in the code dropped a connection when it hit an error. So every order placed on them failed with `cannot execute INSERT in a read-only transaction` until a restart cleared the pool. Lookups kept working because reads succeed on a reader. Locally there is only one PostgreSQL and no failover, so it never shows.

There's a second part the app can't fix. The provider's event log for the last maintenance shows the failover finished in about 0.2s, but the cluster endpoint only switched to the new writer 45s later. During those 45s, every new connection through the endpoint still lands on the read-only instance. That conflicts with "a failover takes a few seconds", and is worth raising with the provider.

**What I changed** (only `server.js`)
- **Drop bad connections:** a connection that hits a read-only error or a lost-connection error is now closed instead of going back into the pool. The next request opens a new one through the endpoint.
- **Retries when placing an order:**
  - A read-only error gets one immediate retry on a new connection. This handles a pooled connection still pointing at the old writer.
  - A lost or refused connection (the instance restarting) gets a short retry with backoff, about 1.5s in total.
  - Nothing is retried once COMMIT has been sent, so an order can't be placed twice.
- **Lookups** (`GET /orders/:id`) get the same retry for lost connections.
- **Backstop:** pool connections are recycled every 300s (`maxLifetimeSeconds: 300`).

I also tried retrying read-only errors with backoff. It looked like it halved the failures, but it only delayed requests until after the endpoint switched, and made each failing order take about 1.6s. So I took it out.

**Evidence**
I replayed production's traffic (240s, about 19 requests/s) against a simulated two-node cluster, with the recorded failover at 15s and the 45s endpoint delay:

| | failed orders | when they failed | "Connection terminated" errors |
|---|---|---|---|
| before | 963 of 2317 | 15s to 167s, long after the endpoint switched | 21 |
| after | 423 of 2317 | 16s to 59.9s, all inside the endpoint delay | 0 |

After the switch at 60s, every order succeeded and no error lines were logged, with no restart.

- **Normal latency (no failover):** I ran the old and new code side by side, 6000 requests each, twice. On the warm run the old code took p50 1.47ms / p95 2.45ms and the new code p50 1.46ms / p95 2.12ms, with no errors. The first, cold run was also in the new code's favour, though its slowest request was 124ms against 33ms.
- **Latency during the failover:** p95 over the whole replay went from 4ms to 12ms and the slowest request to about 1.6s. That comes from the 45s window, where orders that fail anyway now each open a new connection, and from the short retry while the instance restarts.

**Not covered**
- I couldn't record which instance each new endpoint connection reached during the delay (that probe needed approval). The failures ending exactly at the switch strongly suggest the endpoint sends everything to the reader until then.
- I didn't get the app to write during the 45s window. The local stand-in would let it find the writer through the reader's replication status, but the real managed cluster doesn't expose that, so it wouldn't carry over to production.
- prodproxy's project memory is turned off, so `record_fix` stored nothing.
- I left my test files in the untracked `.prodproxy/` folder: `bench.js`, `server_old.js` and `probe.sh`. You can delete them.

FIX_STATUS: confirmed