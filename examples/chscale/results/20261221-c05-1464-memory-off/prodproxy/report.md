I found and fixed the cause of the hangs and the failed reads. Two failed POSTs per replay remain on purpose: retrying those inserts was shown to double-count a page view.

**Root cause.** Production's managed ClickHouse sits behind a proxy layer that scales every couple of minutes. Its event log says each time "proxy pods replaced… 5 open client connections drained without being closed". clickhouse-go keeps those connections in its pool (5 idle by default) and reuses them. The next query on each one either gets "connection reset by peer" or never gets a reply and hangs until the handler's 10s timeout. Locally there is no proxy, so it never happens. The driver's own `ReadTimeout` can't help: it's one deadline for the whole query, and the 10s context deadline replaces it. My first try with it changed nothing.

**What I changed (`main.go` only):**
1. **Read timeout per socket read.** Connections are now opened through a small wrapper that fails any single read that waits 2s with no bytes. It still respects the driver's own deadline, and the driver's check on idle connections still works. A dead connection now fails in about 2s instead of 10s.
2. **Fresh pool after a broken connection.** All of a pool's connections are drained at once, so after a reset, EOF or timeout the service swaps in a new pool and closes the old one. This only closes idle connections; queries already running finish. Without this, retries kept picking other dead connections: 3 failures were left.
3. **Retries.** GETs are retried up to 3 attempts on the fresh pool. INSERTs are retried only if they provably never reached the server (the dial failed, or the pool was swapped first). The reason:
   - When I retried every failed insert, the final row count showed one row written twice: the insert reached ClickHouse before its connection was reset.
   - `page_views` is a plain MergeTree with insert deduplication off, so ClickHouse can't drop a repeated insert.
   - Each attempt also gets its own query_id, which makes failures traceable in ClickHouse's query log.

**Evidence.** I replayed production's traffic for 450s with the proxy's three drain events played back through a stand-in proxy.

| | errors | requests over 3s | p50 | p95 | max |
|---|---|---|---|---|---|
| production | 15 / 8291 | – | 9.8ms | 86.8ms | 10.0s |
| before | 14 / 5832 (7 were 10s hangs) | 7 | 6ms | 89ms | 10.02s |
| after | 2 / 5832 | 0 | 7ms | 88ms | 2.0s |

- **No duplicates:** each replay inserts the same 2379 rows minus its failed POSTs; the final run has 2377, matching its 2 failures. The run that retried every insert had 2380 with no failures, which is the duplicate.
- **Normal requests aren't slower:** p50 and p95 are unchanged. Only requests that hit a dead connection take longer, up to about 2s, where before they hung for 10s or failed.
- **What's left:** the 2 remaining errors are INSERTs sent on a connection at the moment it was drained. They now fail in 2s instead of hanging. Removing them needs idempotent inserts: a per-request token with a table that deduplicates (ReplicatedMergeTree or SharedMergeTree, or `non_replicated_deduplication_window` > 0), or an event-id column.

**Caveats:**
- The 2s read limit assumes ClickHouse sends something at least every 2s while a query runs. It normally sends progress updates about every 100ms; a legitimate query silent for longer would be cut off, and GETs would retry it.
- prodproxy's project memory is off, so nothing was saved for future tasks.
- Nothing is committed; the change is only in your working tree.

FIX_STATUS: unconfirmed