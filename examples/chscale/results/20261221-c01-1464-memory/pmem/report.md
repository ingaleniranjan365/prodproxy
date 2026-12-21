I fixed it: in a replay of production's traffic and scaling events, failures dropped from 14 to 0 and the 10-second hangs are gone, with no change in latency for normal requests.

**Root cause.** In production, the managed ClickHouse sits behind the provider's proxy layer, and that layer replaces its pods when it scales. The provider's event log shows this every ~2 minutes, each time with "5 open client connections drained without being closed." Those connections stay open but are dead: a query on one either gets an immediate connection reset (the EOF/reset 500s) or no answer at all, so it hangs until the 10s request deadline. The clickhouse-go driver checks a pooled connection before reusing it, but that check only catches connections the other side has closed, so it keeps handing out the dead ones. The driver's `ReadTimeout` doesn't help, because the request deadline overrides it. Locally the service talks to ClickHouse directly, so this never happens.

**What I changed (`main.go` only).**
- **Retry on a broken connection:** each query now runs through a small `withRetry` helper. When a query fails because the connection broke (not because ClickHouse rejected it), the service throws away the whole connection pool and retries on new connections. A plain retry isn't enough, because the next pooled connection was opened before the scaling event and is dead too. If several requests fail at once, the pool is still replaced only once.
- **Shorter first attempt:** attempts before the last are capped at 2s, so a connection that never answers costs 2s instead of failing the request at 10s. The last attempt gets whatever is left of the 10s budget.
- **Normal requests do the same work as before:** no ping, no extra round trip, no shorter connection lifetime. I didn't use a shorter connection lifetime because the scaling kills connections of any age, so it would only help if every request opened a new connection, which would make requests slower.

**Evidence.**
- **Before**, in a 420s replay of production's traffic with its scaling events: 14 failures out of 6,899 requests (7 resets, 7 hanging to 10,002 ms), clustered at each event. This matches production (15 failures out of 8,878, max 10,003 ms).
- **After**, same replay and same faults, 4 scaling events: 0 failures out of 8,239 requests, slowest request 2,081 ms. The log shows exactly one pool replacement per scaling event.
- **Speed:** p50 read 11 ms before and 14 ms after across the two replays, but they covered different stretches of the traffic. To settle it I ran old and new binaries side by side against ClickHouse, 4 alternating rounds of 5,000 requests:

| | old | new |
|---|---|---|
| p50 | 8.6–12.0 ms | 8.5–12.2 ms |
| p95 | 166–171 ms | 157–170 ms |
| p99 | 214–224 ms | 212–221 ms |

No difference.

**Caveats:**
- **Possible double-counted page views:** the retry also re-runs `INSERT`s. When a connection dies after the insert was sent, there's no way to tell whether ClickHouse received it, so a page view could occasionally be counted twice. The table is plain MergeTree with no insert deduplication. Not retrying would mean dropping the view and returning a 500, as before.
- **Slow healthy queries:** a healthy query slower than 2s would now be cut off and retried once. The slowest healthy request I saw was 1.26s under full load. Raise the 2s in `main.go` if you expect slower queries.
- **prodproxy record:** prodproxy saved the fix in quarantine (pending review) rather than in project memory, because my test files were created after the "after" replay.
- **Cleanup needed:** two temporary folders of mine are still in the repo and need your approval to delete: `abtest_tmp/` (the side-by-side test) and `.tmpvendor/` (a copy of the driver's source I made to read it). Both are untracked and not part of the build.

FIX_STATUS: confirmed