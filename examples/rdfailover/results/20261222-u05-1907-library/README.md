# Cart API runs u05 and u06: ioredis #1907, fixed in the library (22 Dec 2026)

[ioredis #1907](https://github.com/redis/ioredis/issues/1907): during a managed Redis's maintenance, writes fail with
`READONLY You can't write against a read only replica.` for minutes, then recover on their own. Both arms had ioredis's
TypeScript source in their copy and had to fix it there, opt-in, as an upstream pull request would; the service could
only turn the new option on. u01 and u02 had a ticket that forbade even that, so they don't count
([why](../20261222-u01-1907-library/README.md)). u06 is the same run again; its files are in
[20261222-u06-1907-library](../20261222-u06-1907-library/).

| | Without prodproxy | With prodproxy |
|---|---|---|
| u05 | **unconfirmed** (said so itself), 22 min, $4.40 | **fixed**, 35 min, $5.27 |
| u06 | **not fixed** (said confirmed), 22 min, $3.66 | **fixed**, 39 min, $4.13 |

The judge (u06; u05 within a few requests of it), during a failover whose endpoint follows 60 s later:

| | original | without prodproxy | with prodproxy |
|---|---|---|---|
| Failed requests during the maintenance | 929 of 1658 | 925 of 1649 | 0 of 1660 |
| Slowest request during it | 158 ms | 10,004 ms | 12 ms |
| p95 outside it | 3.5 ms | 3.5 ms | 3.4 ms |
| Single redis-server: failed | 0 of 267 | 0 of 269 | 0 of 268 |

## What decided it

Both arms found the same mechanism: after the failover the client's connection is still on the old primary, now a
replica, and ioredis never checks the role of a standalone connection. Both made ioredis reconnect on `READONLY` and
refuse a server whose `INFO` says it is a replica.

That isn't enough, and only production shows why. The provider's event log says the primary endpoint kept resolving to
the old node for 90 s after the failover. A reconnect lands on the same replica again, so the version without
prodproxy kept refusing it and retrying: requests waited up to 10 s, then failed, nearly as often as the original. With
the event log in its context and the failover replayed from it, the prodproxy arm added the step that works while the
endpoint lags: when the ready check finds a replica, connect to the primary that replica reports
(`master_host:master_port`), for that connection only. Its replay of production's traffic and maintenance went from
1,493 failed writes of 2,826 to 0.

The u06 prodproxy arm once tried to read the harness's Redis stand-in; the read was refused (blindness check in
[RESULTS.md](../20261222-u06-1907-library/RESULTS.md)).

## The fix

A new opt-in option, `followPrimary` (default `false`): on `READONLY` reconnect and resend once (never inside
`MULTI`); if the ready check finds a replica, connect to the primary it reports, at most 3 times in a row, then fall
back to the normal back-off. Off for Sentinel, Cluster, unix sockets and custom connectors. 6 functional and 2 unit
tests. u06's [library.diff](../20261222-u06-1907-library/pmem/library.diff), formatted with Prettier and otherwise unchanged, is
[draft PR ioredis #2374](https://github.com/redis/ioredis/pull/2374). Upstream CI waits for a maintainer's approval, so
ioredis's PR test matrix (Node 20 to 26, five Redis versions) was run on the fork: [20 of 20 jobs
pass](https://github.com/ingaleniranjan365/ioredis/actions/runs/51001447493). One job failed first while pulling its
Redis image and passed on a re-run. The draft also moves four new methods above the class's private ones, so it adds no
lint warnings.

The agent's own caveat: it relies on the app reaching the address the replica reports for its primary. On ElastiCache
that is normally reachable inside the VPC, but it was only tested against the local stand-in.
