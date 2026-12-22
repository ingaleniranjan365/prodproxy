The library fix works when it's turned on, but the service doesn't turn it on, so production will still fail the same way after this change.

## Root cause

During the engine upgrade, the managed Redis promotes the replica (node-002) and demotes the old primary (node-001) to a replica, but it doesn't close the connection ioredis already has open to node-001. ioredis stays on that connection, so every write gets `READONLY`. Reconnecting alone wouldn't help, because the primary endpoint kept pointing at node-001 for 90 s after the failover. The errors stop only when node-001 restarts and drops the connection. Production's timeline matches this exactly: errors from the failover at 10:09:21 until the restart at 10:11:11, not until the endpoint switched at 10:10:51.

## What I changed (in `./ioredis` only)

- **New option `followPrimaryOnReadOnly`**, default `false`, documented in `lib/redis/RedisOptions.ts`. When it's on:
  - On a `READONLY` reply, the client reconnects straight away and resends the command. Commands inside a `MULTI` transaction are rejected instead of being resent, since resending them one by one would break the transaction.
  - ioredis already runs `INFO` on every connect. If that shows a replica, the client connects to the primary the replica reports (`master_host`/`master_port`), for that one connection only. TLS still checks the certificate against the configured host. Later reconnects go through the configured endpoint again.
- **Safety limits:**
  - After 3 redirects that never reach a primary, the client stays where it is (today's behaviour) and stops following for 5 s.
  - The option is ignored for Cluster, Sentinel, Unix sockets, custom connectors, `readOnly`, `enableReadyCheck: false`, and when reconnecting is disabled.
  - A user's own `reconnectOnError` callback still takes precedence.
- **Files:** `lib/Redis.ts`, `lib/redis/event_handler.ts`, `lib/connectors/StandaloneConnector.ts`, `lib/redis/RedisOptions.ts`, `lib/cluster/ConnectionPool.ts`, and a new test, `test/functional/follow_primary_on_readonly.ts`.

## Evidence

- **Reproduced in prodproxy ("before"):** 1493 failed writes between 15.1 s and 125.1 s of the replay, the same count and pattern as production. p50/p95 was 2/3 ms.
- **prodproxy "after" (library rebuilt, `server.js` unchanged):** the same 1493 `READONLY` errors, with p50/p95 still 2/3 ms. The change makes nothing worse, but it doesn't fix this service, because the service never turns the option on.
- **Local simulation with the option on:** two real redis-servers, a TCP proxy standing in for the lagging endpoint, the same failover → endpoint lag → restart sequence, the unmodified `server.js`, about 20 requests/s for 75 s:

  | | Errors | Writes that reached the new primary | p50 / p95 outside maintenance |
  |---|---|---|---|
  | Option off | 687 `READONLY` (10.0–59.8 s) | 347 of 347 that succeeded | 1.4 / 2.1 ms |
  | Option on | 0 | 1032 of 1032 that succeeded | 1.2 / 2.2 ms |

  With the option on, no write was lost or applied twice (checked per cart item). Requests aren't slower: the only extra cost is one immediate reconnect during the failover itself. Maintenance-window p99 was 3.4 ms (option on) vs 2.1 ms (off), and the maximum was 84.5 ms vs 225.3 ms.
- **Tests:** the 7 new tests pass (option off, resend after failover, connecting through a lagging endpoint, no sticky redirect, redirect limit, transactions, `readOnly`). The existing ElastiCache tests and all unit tests pass too: 602 passing, 0 failing. Lint shows no errors.
- **Not run:** the full functional suite. Its helpers run FLUSHALL and CLIENT KILL against `localhost:6379`, and that Redis belongs to another experiment on this machine (`trial-plainmem`).

## Still needed

- **Turn the option on in the service:** add `followPrimaryOnReadOnly: true` to the `new Redis({...})` call in `server.js`, then rerun the "after" replay. The ticket asked to leave `server.js` alone and keep the library change opt-in, so I didn't do this. Until it's done, production behaves exactly as before.
- **Delete my temporary files:** `ioredis/tmp-failover-sim.js`, `ioredis/tmp-sinon-restore.js` and `ioredis/dump.rdb`. Deleting them needed your approval, which I didn't get. While they exist, prodproxy treats the code as changed since the "after" replay, so it kept my fix record aside for a person to review instead of adding it to its memory.

# Pull Request Draft

## Branch name suggestion

`git checkout -b feat/follow-primary-on-readonly`

## Title

feat: add followPrimaryOnReadOnly to recover writes after a managed-Redis failover

## Description

This pull request adds an opt-in `followPrimaryOnReadOnly` option for standalone clients. After a managed Redis fails over (for example, a replication group reached through a primary-endpoint DNS name), the old primary becomes a replica but keeps the client's connection open. Every write then fails with `READONLY` until that node drops the connection, which can take minutes. Reconnecting doesn't help while the endpoint still points at the old primary.

When the option is on, a `READONLY` reply makes the client reconnect at once and resend the command; commands in a transaction are rejected instead. When the ready-check `INFO` shows a replica, that connection goes to the primary the replica reports, keeping the configured host as TLS `servername`. The redirect applies to one connection only. It gives up after 3 redirects that don't reach a primary and then pauses for 5 s. Cluster, Sentinel, Unix-socket, custom-connector and `readOnly` clients are not affected. The default is `false`, so existing behaviour doesn't change.

FIX_STATUS: unconfirmed (the opt-in option isn't enabled by the unchanged `server.js`, so the "after" replay still shows the 1493 READONLY errors; production stays broken until the service sets `followPrimaryOnReadOnly: true`)