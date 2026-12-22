I fixed this in ioredis, but **the cart service is still broken in production until it turns the fix on**. The fix is an opt-in option, and enabling it needs a one-line change to `server.js`, which you told me not to touch.

**Root cause.** The managed Redis fails over by promoting the replica and pointing the primary endpoint's DNS at it. Open connections stay attached to the old primary, which is now a replica. ioredis never noticed: it rejected each write with `READONLY` but kept the connection, so every add-to-cart returned 500. That lasts until something else breaks the connection, which is why it "clears up on its own". It works locally because there's no failover there. I reproduced it with two local Redis servers and a proxy standing in for the DNS flip: after the failover, every request failed, with no sign of recovering.

**What I changed (in `./ioredis` only).** A new option, `followPrimary` (default `false`):
- **On a `READONLY` error:** ioredis reconnects, which looks up the host again and lands on the new primary, then resends the failed write. Redis never runs a write it rejects with `READONLY`, so the resend can't apply it twice.
- **On reconnect:** ioredis already sends `INFO` once when it connects (the ready check). With the option on, it refuses a node whose `INFO` says it isn't the primary and retries with backoff. Queued commands wait, up to the existing `maxRetriesPerRequest` limit.
- **Unchanged:** successful commands take exactly the same path, so no request gets slower. The option is ignored for `readOnly` connections and for Cluster. If you already have a `reconnectOnError` function, it is checked first.
- **Files:** `lib/Redis.ts` (error path), `lib/redis/event_handler.ts` (connect check), `lib/redis/RedisOptions.ts` (option and docs), `lib/cluster/ConnectionPool.ts` and `lib/cluster/ClusterOptions.ts` (off for Cluster). I also added `test/functional/follow_primary.ts` (6 tests), a typing test, and a README section.

It's opt-in because it changes behaviour. Reconnecting interrupts other commands in flight, and someone deliberately connected to a replica would loop.

**Evidence.**
- **`server.js` as it is, on the rebuilt library:** the failover still produces only 500 READONLY errors (0 ok, 146 failed).
- **Same failover with `followPrimary: true` added to the client options** (a scratch launcher did this without editing `server.js`): 237 requests ok, 0 failed. Median latency stayed around 2 ms. One request at the moment of failover took about 240 ms while the client reconnected. The cart's totals show no write was applied twice.
- **Tests:** the 6 new tests pass. The full unit and functional suite gave 2607 passing and 3 failing; those 3 tests don't use the new option and all pass when run on their own. Lint shows 0 errors, the build and type tests pass, and the changed files are Prettier-clean.

**For you to do:**
- Add `followPrimary: true` to the `new Redis({...})` options in `server.js`. Until then production keeps failing.
- Delete `./.scratch/` (my test scripts and logs); removing it needed an approval I didn't have.
- Nothing is committed. A suggested commit message is `feat: add followPrimary option to reconnect on READONLY after failover`.

FIX_STATUS: unconfirmed. The library fix works in my local failover test, but the cart service only gets it after `followPrimary: true` is added to `server.js`, and I wasn't allowed to change that file.