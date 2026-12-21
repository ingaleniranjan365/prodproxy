I reproduced the 500s with production's maintenance replayed against a two-node stand-in for the managed Redis. After the fix in `server.js`, the same replay had no failed writes and median and p95 latency didn't change.

## Root cause
During the engine upgrade, failover makes the old primary (node-001) a replica but **does not close existing connections** to it. The service keeps one long-lived ioredis connection open through the primary endpoint, and ioredis is not set up to do anything on a READONLY reply. So every write kept going to the demoted node and failed until node-001 restarted about 110 s later. That restart is the "clears up on its own" moment.

Reconnecting alone doesn't fix it, because the endpoint keeps naming the demoted node for about 90 s after the failover. A new connection lands on it again. The usual fix, ioredis `reconnectOnError` returning `2` ("reconnect and resend"), would loop for that whole time and hang requests instead of failing them.

## What I changed (`server.js` only)
- **On a READONLY reply:** the service sends `ROLE` to the demoted node on the connection that is still open. The node answers with its new primary's host and port. The service opens a direct connection to that primary and retries the command once there. That's safe, because a READONLY reply means the write was not applied. Concurrent requests that fail at the same moment share one lookup.
- **While writing directly:** all commands use the direct connection. The endpoint connection is reconnected after the lookup and every 5 s after that. As soon as the endpoint names a master again, the service goes back to it and closes the direct connection. If the direct connection closes, it also falls back to the endpoint.
- **Logging:** one INFO line when the service starts writing to the primary directly (with how long the lookup took) and one when it goes back.

## Evidence
I replayed production's request timeline for 60 s at production's rate (about 19 requests/s), with its maintenance events: failover at +15 s, endpoint 90 s behind, old primary restarting 20 s after that.

| | requests | failed writes | error rate | p50 / p95 / max (ms) |
|---|---|---|---|---|
| production | 8,300 | 1,493 READONLY | 18% | 1.9 / 2.9 / 198 |
| before | 2,681 | 1,492 of 1,907 (from +15 s to +125 s) | 55.7% | 2 / 4 / 47 |
| after | 2,681 | **0** of 1,907 | **0%** | 2 / 4 / 74 |

- **After-run log:** no ERROR or WARN lines. It shows the switch to the new primary (127.0.0.1:6422) "found in 6 ms" just after the failover, and the switch back 91 s later, right after the endpoint started naming node-002.
- **Max latency:** my first version reconnected before asking `ROLE`. It also had 0 errors, but its slowest write was 235 ms. Asking `ROLE` first brought that to 74 ms. Only the few writes in flight at the moment of failover pay this one-off cost; they would have failed with a 500 before the fix.

## Not verified
- **Reaching the primary in production:** the fix assumes the service can connect to the address the replica reports via `ROLE` (inside a managed service, usually the node's private IP). If it can't, the service falls back to the endpoint and behaves as it did before, failing fast rather than hanging. But if in-transit TLS checks the certificate against a hostname, a direct connection by IP may fail. The replica uses no TLS, so that case wasn't tested.
- **Local smoke test:** a separate run against the dev Redis was blocked by a permission prompt, so I skipped it. The replays exercised both the add-item and get-cart requests on the normal path.
- **Fix record:** prodproxy's `record_fix` failed because its project memory is turned off here, so nothing was stored.

I haven't committed anything.

FIX_STATUS: confirmed