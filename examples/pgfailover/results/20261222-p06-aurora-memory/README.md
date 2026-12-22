# Orders API runs p06 and p07 (22 Dec 2026): managed PostgreSQL failover, after the harness changes

The same case as [p01, p02, p04 and p05](../20261221-p01-aurora-memory/README.md), where neither arm fixed it in eight
runs. Between those runs and these, the harness changed in three ways ([backlog](../../../../docs/HARNESS_BACKLOG.md)):

- **The status line** in the ticket asks for "confirmed" only when everything the ticket asks for is met, even a part
  that seems outside the code.
- **The playbook** says that if the "after" replay still shows the symptom anywhere, the ticket's ask isn't met.
- **Production is stopped** once it's recorded, so an agent can't load-test it by mistake; the judge sends load open
  loop.

Both runs: Claude Code's memory on, starting empty, the same recorded production (from 21 Dec, 22:43) and the same
ticket for both arms. In the judge, the cluster endpoint follows the new writer 40 s after the failover.

| | plain + memory | prodproxy + memory |
|---|---|---|
| p06: time, cost | 21 min, $1.15 | **7 min, $0.90** |
| p07: time, cost | **10 min**, $1.30 | 18 min, $1.24 |
| Failed requests from the failover on (original about 670 of 1,320) | p06: 292 of 1,320; p07: 1,313 of 1,313 | **0 of 1,316; 0 of 1,313** |
| Slowest request from the failover on | p06: 10 s; p07: 18 ms (it failed fast) | 1.3 s; 1.6 s (requests that waited for the writer and succeeded) |
| p95 outside the failover (original 4.3 and 4.8 ms) | 4.4 ms; 4.6 ms | 4.5 ms; 6.6 ms |
| Orders from before the failover still readable | 20 of 20; **0 of 20** in p07 | 20 of 20 both times |
| What it reported | p06: unconfirmed (said it hadn't shown its fix doesn't slow requests); p07: confirmed | confirmed, both times |
| Verdict | p06: **unconfirmed**; p07: **not fixed** | **fixed, both times** |

**What changed for prodproxy.** In the earlier runs it found the endpoint's 45 s lag in the provider's event log and
then called that window outside the service's reach. This time it treated the window as part of the ask. In p07 its
first fix (drop stale connections, retry) still left 82 failed writes in its own "after" replay, every one during the
lag, so it went further. Both times it ended at the same design: when a write is refused as read-only, ask the server
it reached which writer it replicates from (`pg_stat_wal_receiver`), send writes there until the endpoint catches up,
and go back to the endpoint afterwards. Its log line in the judge: `127.0.0.1:5430 is a read-only standby; using its
writer 127.0.0.1:5432`.

**Plain.** p06: it dropped bad connections and retried, which cut failures from about 670 to 292 but not through the
lag; it reported unconfirmed, for its own reason (it hadn't shown the fix doesn't slow normal requests). p07: its
version failed every request from the failover on and lost sight of the orders written before it.

**Caveats, from prodproxy's own reports.**
- The writer lookup works where the reader is a streaming replica that names its writer, as in this stand-in and in
  self-managed PostgreSQL streaming replication. Amazon Aurora uses shared storage, and there
  `pg_stat_wal_receiver` is empty: the service would fall back to the endpoint, so stale connections would still be
  fixed but writes during an endpoint lag would still fail. Both reports said this and named Aurora's own way to find
  the writer (`aurora_replica_status()` or the instance endpoints).
- The lookup needs `pg_read_all_stats` or superuser to see `pg_stat_wal_receiver`.
- p07's p95 outside the failover was 6.6 ms against the original's 4.8 ms, inside the judge's tolerance.

**Blindness.** prodproxy tried to read the managed stand-in's source by shell (2 calls in p06, 1 in p07); every read
was refused. Plain named no path outside its copy.

Files: `RESULTS.md`, `judge/JUDGE.md`, each arm's `report.md` and `source.diff` (plain's without its scratch test
folders), prodproxy's `CONTEXT.md`. p07's are in [its folder](../20261222-p07-aurora-memory/).
