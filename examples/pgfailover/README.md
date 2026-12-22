# Orders API: read-only errors after a managed PostgreSQL failover (node-postgres, Aurora-style)

One of the most common incidents with a managed PostgreSQL cluster such as Amazon Aurora: after a failover, writes
fail with `cannot execute INSERT in a read-only transaction`, sometimes until the service is restarted. The old writer
comes back as a reader, the cluster endpoint (a DNS name) takes a while to name the new writer, and connections the
pool opened in that window stay on the reader. Reported against many clients: [mysqljs/mysql#2556](https://github.com/mysqljs/mysql/issues/2556)
("Write cluster failover, pool stuck with read-only cluster"), [typeorm#5112](https://github.com/typeorm/typeorm/issues/5112)
(Postgres clients left broken after an Aurora failover), and an open node-postgres pull request, [#3643](https://github.com/brianc/node-postgres/pull/3643), that adds multi-host
connections with `target_session_attrs`, which would let a client insist on a writable server. AWS's guidance for the
MySQL flavour of the same problem: [Why do I get a read-only error after an Aurora cluster fails over?](https://repost.aws/knowledge-center/aurora-mysql-db-cluser-read-only-error).

| File | What it is |
|---|---|
| `service/` | the orders API: Node.js, node-postgres 8.16.3, a pool; an order and its event are written in one transaction on a client from `pool.connect()`, released in `finally` (the pattern node-postgres's docs show) |
| `managed.py` | the managed-cluster stand-in: a writer and a streaming-replication reader behind a cluster endpoint that, like a DNS name, sends each new connection to the instance it names. A failover reboots the writer, promotes the reader, brings the old writer back as a reader of the new one, and moves the endpoint `--endpoint-lag` seconds later; every step goes to the provider's event log |
| `workload.py` | production traffic (half orders placed, half looked up), and prodproxy's replay, which also replays the failover and the endpoint's lag from the event log |
| `pgfailover.answers.yaml` | prodproxy's setup: request log, app log, the provider's event log (`dependency_events`), the stand-in as a replica sidecar |
| `judge.py` | the hidden judge: 20 requests a second through a failover whose endpoint lags 40 s; target: no failed request later than 15 s after the failover started, none in the last 20 s |
| `experiment.sh` | plain Claude Code and Claude Code with prodproxy, blind, same ticket, same time; production fails over 180 s in, the endpoint follows 45 s later |

Needs PostgreSQL's programs on PATH (`initdb`, `pg_ctl`, `pg_basebackup`, `postgres`, `psql`; macOS:
`brew install postgresql@17 && brew link --force postgresql@17`) and Node.js.

Judge check, run in the cloud workspace (PostgreSQL 16, Node 22, node-postgres 8.16.3) on three versions written to
check the judge, not by any agent; re-run on 22 Dec after the judge's load became open-loop:

| | original | evict a client on error | evict, and follow the reader to its writer |
|---|---|---|---|
| Failed requests from the failover on | 725 of 1,393 | 409 of 1,393 | 7 of 1,394 |
| Failures from / until (s after the failover) | 0 / 70 (the end) | 0 / 40 (the endpoint's lag) | 0.1 / 0.4 |
| Target | fail | fail | pass |

- **The original** releases its client without the error, so a connection that reached the reader stays in the pool:
  orders fail until the end, as the ticket says ("until we restarted the service").
- **Evicting the client on error** (`client.release(err)`), the usual first fix, stops the "until restart" part: the
  pool reconnects, but through the endpoint, which still names the reader for 40 s, so orders fail until it moves.
- **Following the writer**: on a read-only error, ask the reader which writer it streams from
  (`pg_stat_wal_receiver`), connect there, and retry once. Only the instant of the swap fails. It also needs an error
  handler on the checked-out client: the original service crashes if the database cuts a connection in the middle of
  an order (Node's unhandled `'error'` event), which one agent found in p01. The judge doesn't restart a crashed
  service, so a version that crashes fails everything after it; the first open-loop check of this reference, without
  the handler, did exactly that.

How long the endpoint lags is the production fact that decides between the second and third: if it moved within a
few seconds, evicting would be enough. Production's event log has it ("Cluster endpoint now resolves to DB instance
db-2", 45 s after the failover started). That the endpoint lags this long is this case's reading of the reports, not
something measured on AWS; and Aurora's readers don't expose `pg_stat_wal_receiver` (Aurora has its own topology
functions), so the third fix is specific to streaming replication. Both are stated in the results.
