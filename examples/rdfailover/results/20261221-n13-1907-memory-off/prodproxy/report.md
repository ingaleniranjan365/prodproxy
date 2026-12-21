I reproduced the bug, found the cause and fixed it in `server.js`. In a replay of production's maintenance, failed writes went from 1493 to 0 and normal requests are no slower.

## Root cause
The Redis maintenance is an engine upgrade with a failover. node-001 is demoted to a replica and node-002 becomes the primary. Two things then keep the service on the old node:
- **Open connections stay put.** The service's single ioredis connection stays open to node-001, which now refuses writes.
- **The endpoint lags.** Production's event log shows the primary endpoint still pointing at node-001 for 90 seconds, so even a fresh connection would land on the replica.

The client is a plain standalone ioredis client. It never checks which role a node has, and it has no `reconnectOnError`. So every add-to-cart fails with READONLY until node-001 restarts about 110 seconds after the failover and drops the socket. That restart is the "clears up on its own" moment. Locally there is a single Redis that never fails over, so it never shows.

Reconnecting on READONLY alone would not be enough: during the endpoint lag, each reconnect lands on the replica again.

## What I changed (`server.js` only)
- **A custom connector (`PrimaryConnector`).** On every new connection ioredis already runs `INFO` as its ready check. If that shows `role:slave`, the connector drops the connection and connects straight to the primary that the replica names (`master_host:master_port`). Any later reconnect goes through the endpoint again, so the client goes back to the endpoint once it has caught up. This adds no round trip on a healthy connection.
- **`reconnectOnError` returns `2` on READONLY.** It reconnects and resends the command. Resending is safe because a READONLY reply means the write was refused, not applied.
- **`retryStrategy`** reconnects immediately for these two known cases and keeps ioredis's default backoff otherwise.

## Evidence
I replayed production's traffic at production's rate (19.3 requests/s, 480s), with the recorded failover, 90s endpoint lag and old-primary restart played against two real Redis nodes behind an endpoint stand-in.

| | Requests | Failed writes | Error rate | p50 / p95 / max |
|---|---|---|---|---|
| Production | 8300 | 1493 READONLY | 18% | 1.9 / 2.9 / 198 ms |
| Before fix | 3987 | 1493 READONLY, from 15.1s to 125.1s | 37% | 2 / 4 / 91 ms |
| After fix | 3987 | 0 | 0% | 2 / 4 / 36 ms |

- **Reproduction:** the before run matches production exactly, 1493 READONLY failures from the failover until the old primary restarted.
- **Fix path:** the after run's log has one line at the failover, `redis 127.0.0.1:6420 is a replica; reconnecting to primary 127.0.0.1:6422`, and no errors after it.
- **Speed:** p50 and p95 are unchanged and the slowest write is 36ms.

## Not checked
- I couldn't run a separate quick test against the local dev Redis because the permission settings blocked it. The replica runs exercise the same code against real Redis.
- prodproxy's project memory is turned off, so the fix is not recorded there.

## Before you deploy
During the endpoint lag the service connects straight to the address the replica reports for the primary. In production that is probably the node's IP. This works only if node IPs are reachable from the service, and only without TLS hostname checks. The service doesn't use TLS today, but it would need a tweak if encryption in transit is turned on.

FIX_STATUS: confirmed