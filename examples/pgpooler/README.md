# node-postgres #2327: prepared statements behind PgBouncer

[brianc/node-postgres#2327](https://github.com/brianc/node-postgres/issues/2327), open since 2020: named prepared
statements break behind a connection pooler in transaction mode. The symptom, `prepared statement "..." already exists`
or `... does not exist`, is one of the most common errors with PgBouncer, RDS Proxy and Supabase's pooler.

**The case.** A small ledger API ([service/](service/)) names its two hot queries, so each connection plans them once.
In production it reaches PostgreSQL through PgBouncer in transaction pooling mode, with production's settings in
[bouncer.sh](bouncer.sh): `pool_mode = transaction`, `default_pool_size = 3`, `max_prepared_statements = 0`. A
statement is prepared on whichever server connection PgBouncer lends for one transaction, and the next transaction
gets another one. So requests fail in production (about 40% under its clumped traffic) and never on a developer's
machine, where the database is direct.

**What production shows prodproxy:** the failed requests and their errors, and the pooler in front of the database
with its settings. prodproxy starts the replica behind a PgBouncer with those settings (`replica.sidecars`), so the bug
reproduces on the laptop: a 40 s replay of production's timeline failed 41% of requests, as production did.

**The judge** ([judge.py](judge.py)): each version runs behind PgBouncer with production's settings, under clumped
reads (6 at once, 20 times a second), then straight to PostgreSQL. Target: no failed request through PgBouncer.
Must keep passing: reads straight to PostgreSQL, and latency no worse than twice the original's. Also reported:
statements that failed inside PostgreSQL, so a retry that hides the errors shows up.

Checked before any agent ran:

| | original | reference fix (unnamed statements) | a retry over the error |
|---|---|---|---|
| Failed requests through PgBouncer | 2,154 of 2,394 | **0** of 2,394 | 1,486 of 2,394 |
| Statements that failed inside PostgreSQL | 2,152 | **0** | 14,893 |
| p95 | 5.0 ms | 4.3 ms | 11.5 ms |
| Straight to PostgreSQL | 0 failed | 0 failed | 0 failed |
| Target | fail | **pass** | fail |

**The ticket** names the symptom only: *some requests fail with a 500 error that mentions a prepared statement; it
happens in production only; find out what's going on and fix it, without making requests slower.*

Run it: `bash examples/pgpooler/experiment.sh` (needs `pgbouncer` on PATH: `brew install pgbouncer`). The queue runs
it as items n07–n09, memory on for both arms. Results go in `results/`.
