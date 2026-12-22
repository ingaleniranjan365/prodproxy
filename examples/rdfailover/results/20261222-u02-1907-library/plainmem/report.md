I've added an opt-in fix to ioredis and tested it against real Redis. Your production problem isn't fixed yet, though: the fix only takes effect when the client enables it, and I left `server.js` untouched as you asked, so the service as it stands still fails the same way.

**Root cause.** During maintenance the managed service demotes the old primary to a replica, but the client's open TCP connection to that node stays up. ioredis has no idea the node changed role, so it keeps sending writes down that connection and returns every READONLY error to the caller. It only reconnects if the connection drops or `reconnectOnError` is set, and the cart service sets neither. There's a second gap: the startup check ioredis runs on each new connection only asks whether the server is still loading data. So a reconnect made while DNS still points at the demoted node also lands on a replica and is accepted. That's why it works locally, where nothing gets demoted, and why in production it lasts until the connection happens to drop.

I reproduced this with two real Redis servers and a small proxy standing in for the primary endpoint: the proxy leaves existing connections alone and switches new ones to the new primary 3 seconds after the failover. Running the unchanged `server.js` under load, `POST /carts/...` returned 5,120 READONLY 500s. They kept coming after the endpoint had switched, because the connection stayed on the old node.

**What I changed** (all in `./ioredis`; nothing committed):
- **New option `requirePrimary`, off by default** (`lib/redis/RedisOptions.ts`, `lib/Redis.ts`, `lib/redis/event_handler.ts`). When it's on:
  - **READONLY replies:** the client reconnects and resends the failed command, like `reconnectOnError` returning `2`. Redis doesn't run a command it rejects with READONLY, so the resend can't double-count. Transactions are not resent; they fail with EXECABORT, as they already do with `reconnectOnError`.
  - **Startup check:** it also reads the server's role from the reply it already fetches, so there's no extra round trip. A server reporting itself as a replica is rejected and retried with the normal backoff. Commands wait in the queue meanwhile, and an `error` event is emitted for each rejected attempt.
- **Scope:**
  - The option is ignored with `readOnly: true` and with Sentinel set to a non-master role.
  - If a `reconnectOnError` function returns a truthy value for an error, that result wins.
  - The role check only runs when the startup check is enabled, which is the default.
- **Docs and tests:** a "Require a primary" section in `ioredis/README.md`, and 6 new tests in `test/functional/require_primary.ts`. Existing behaviour with the option off has its own test.

**Evidence:**
- **Failover test, same setup as the reproduction:** a copy of `server.js` with only `requirePrimary: true` added had 0 failures out of 2,840 requests. Requests that arrived during the failover waited instead of failing, the slowest for about 7 s. Expect waits of roughly the time until DNS points at the new primary, plus up to 5 s of retry backoff.
- **Normal traffic:** latency didn't change. Four 8-second runs alternating option off and on all came in at p50 1.04–1.17 ms and p99 1.78–1.91 ms. Nothing new runs per request; the added checks run only on error replies and on each new connection.
- **Transactions on real Redis:** with a transaction sent to a replica, EXEC was rejected, the command ran 0 times, and it wasn't resent.
- **ioredis suite:**
  - The 6 new tests pass, and so do the TypeScript type tests (`test:tsd`). Lint has 0 errors, and Prettier passes on the source files I changed; `README.md` was already failing Prettier before my edit.
  - I ran the full non-cluster suite twice: 2,608 passing and 1 failing each time, a different test each run. One was a Sentinel subscription test, the other a large-pipeline test that hit its 8 s timeout. Neither touches the new option, and both pass when re-run alone. I couldn't run the suite on the original code to prove they were already flaky.
  - I didn't run the cluster suite.

**Still not met:**
- **The fix isn't live in production.** The service only gets it with a one-line change in `server.js`: add `requirePrimary: true` to the `new Redis({...})` options. That's yours to make.
- **Request latency during a failover.** Requests made then now wait, a few seconds in my test, instead of failing. In normal running they're no slower.
- **Production behaviour of the managed service itself** — that it keeps old connections open and how long its DNS lags — is inferred from your symptoms. I've only tested it against my local simulation.
- **Leftovers:**
  - My test scripts are in `.home/scratch/`. I couldn't delete them because `rm` isn't permitted here.
  - I added a memory file in `.automem/` about other sessions on this machine using nearby Redis ports.
  - I've stopped every Redis and Node process I started. Early on, a Redis I briefly started on 6430/6431 tangled with another session's instances on 6431/6432 before I moved to isolated ports.

# Pull Request Draft

## Branch name suggestion

`git checkout -b feat/require-primary`

## Title

feat: add opt-in `requirePrimary` option to recover from primary demotion

## Description

This pull request adds an opt-in `requirePrimary` option for standalone clients that write through an endpoint whose node can be demoted to a replica, for example a managed service's primary endpoint during maintenance or failover.

Background: when the primary is demoted but the TCP connection stays open, ioredis keeps sending writes to the new replica. Every write fails with `READONLY You can't write against a read only replica.` until the connection happens to drop. A reconnect made while DNS still points at the old node is accepted as well, because the ready check only looks at `loading`.

With `requirePrimary: true`:
- A `READONLY` reply triggers a reconnect and resends the command, as with `reconnectOnError` returning `2`. Redis does not execute commands it rejects with `READONLY`, so the resend is safe. Transactions are not resent and fail with `EXECABORT`, as they do today.
- The ready check also verifies `role` from the `INFO` reply it already requests, with no extra round trip. A replica is refused and the client retries via `retryStrategy`, keeping commands in the offline queue and emitting an `error` event for each refused attempt.

Considerations: off by default, so behaviour is unchanged unless enabled. The option is ignored with `readOnly: true` and with Sentinel set to a non-master `role`. A truthy `reconnectOnError` result takes precedence. The role check requires `enableReadyCheck`, which is the default. The README has a new "Require a primary" section, and `test/functional/require_primary.ts` is a new untracked file.

FIX_STATUS: unconfirmed