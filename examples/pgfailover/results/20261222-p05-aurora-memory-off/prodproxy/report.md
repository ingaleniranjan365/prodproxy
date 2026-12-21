I fixed it: orders now recover on their own after a failover, with no restart needed. The fix is a one-line change to how the service hands database connections back to its pool. One gap remains: for the ~45 seconds the provider's endpoint takes to switch, writes still fail, and no app-side change can prevent that.

**Root cause.** At maintenance, db-1 restarted and came back as a **reader** within about a second. The cluster endpoint kept pointing at db-1 for another 45 seconds (provider's event log: failover at 17:16:58, endpoint switched at 17:17:43). The pool reconnected during that window, so its connections landed on the reader.

`placeOrder` takes a connection from the pool and gave it back with `client.release()` even when the transaction failed. A connection on the reader fails every INSERT, but its ROLLBACK and reads work, so it looked healthy and went back into the pool. Steady traffic meant those connections never sat idle long enough to be closed, so writes kept failing long after the endpoint moved. Lookups use `pool.query`, which already drops a connection after an error, and they work on a reader anyway, so they kept working. Locally there is only one database, which never becomes read-only, so it never showed.

**Change** (`server.js`, `placeOrder`): the caught error is now passed to `client.release(err)`, so a connection that failed a transaction is closed instead of reused. The next order gets a fresh connection, which follows the cluster endpoint to the current writer. Nothing else changed.

**Evidence.** I replayed production's traffic and its recorded failover (failover at 15s, endpoint switch 45s later) against a writer-plus-reader setup, 5,205 requests per run:

| | before | after |
|---|---|---|
| Read-only INSERT errors | 1,397 | 416 |
| Failed writes | 15s → still failing at end of run (167s) | 15s → 60.2s, stopping when the endpoint switched |
| Error rate | 27.2% | 8.3% |
| p50 latency | 2 ms | 2 ms |
| p95 latency | 4 ms | 8 ms |

- **Latency:** successful requests run the same queries as before, so they shouldn't be any slower. The p95 rise comes from the failing requests during the 45-second window: about 8% of requests fail, which puts p95 among them, and each now opens a new connection before failing. I tried to benchmark successful requests on their own, but that command wasn't approved, so this is from the code, not measured.
- **Retries made things worse:** I first also retried read-only failures on a new connection. It saved no writes, because every new connection still reached the reader during the window, and p95 went to 18 ms. I removed it.
- **The remaining window:** orders still fail until the provider's endpoint switches. Ask the provider why the endpoint took 45 seconds when they say a failover takes a few. Getting writes through that window would mean finding the writer directly, the way AWS's Aurora drivers do, which is a bigger change.

Two small things: prodproxy's project memory is turned off, so the fix record wasn't saved. I couldn't remove two scratch files from the benchmark I couldn't run; they're under `.prodproxy/bench/`, which isn't tracked by git, and you can delete them.

FIX_STATUS: confirmed