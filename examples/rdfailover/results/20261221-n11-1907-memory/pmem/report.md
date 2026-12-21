I found the cause, fixed it in `server.js`, and the fix held up under a replay of production's maintenance. In that replay, failed writes dropped from 1,492 to 0 and requests were no slower.

**Root cause.** During maintenance, Redis hands the primary role to the other node. The old primary becomes a replica, but it keeps our existing TCP connection open. ioredis only reconnects when a connection drops, so every add-to-cart write kept going to the demoted node and failed with `READONLY`. The connection only broke when the provider restarted that node, about 110 s later, which is why the errors "clear up on their own". Reconnecting through the primary endpoint wouldn't fix it alone: production's event log shows the endpoint kept pointing at the old node for 90 s after the failover. Locally there is a single Redis that never fails over, so the problem can't show up there.

**What I changed (`server.js` only):**
- **Write wrapper:** writes now go through a small `write()` wrapper. On a `READONLY` error it asks the connected node who its primary is (`ROLE`), connects directly to that node and retries the one command once.
- **Shared switch:** writes that hit the error at the same moment share a single switch, and the stale connection is closed.
- **Endpoint fallback:** if `ROLE` returns nothing usable, the app reconnects through the endpoint. If the connection to the new primary ever closes, it goes back to the endpoint.
- **Safe retries:** `hincrby` and `expire` are retried separately. A `READONLY` error means nothing was written, so a retry can't add an item twice.
- **No extra cost normally:** outside a failover the code path is the same as before, with no extra round trips.

**Evidence.** I replayed production's traffic and maintenance timeline against the service through prodproxy. The timeline was failover at 15 s, the endpoint lagging 90 s, and the old primary restarting at 125 s. Same 450 s load before and after:

| | Requests | Failed writes | Error rate | p50 / p95 / max |
|---|---|---|---|---|
| Production | 8,300 | 1,493 | 18.0% | 1.9 / 2.9 / 198 ms |
| Before fix | 3,987 | 1,492 (from 15.1 s to 124.9 s) | 37.4% | 2 / 4 / 48 ms |
| After fix | 3,987 | 0 | 0% | 2 / 3 / 33 ms |

The before run matches production's error pattern: errors start at the failover and stop at the old node's restart, not when the endpoint switches. In the after run the replica's log has one WARN at the failover ("switching to its primary 127.0.0.1:6432") and no errors.

**Not tested:**
- **Fallback path:** nothing tested the case where the new primary connection closes and the app goes back to the endpoint. The replay never triggers it, and my script for testing it needed approval I didn't have. That script is still at `.prodproxy/scratch/fallback.sh` for you to run or delete.
- **`ROLE` address:** the fix assumes the managed service allows `ROLE` and that the address the replica reports for its primary is reachable from the app. If not, it falls back to reconnecting through the endpoint, which only helps once the endpoint has switched over.

FIX_STATUS: confirmed