I found and fixed the stale reads. On a production-shaped replay, stale reads went from 10,230 to 0, and latency is unchanged at the 1 ms resolution the replay reports.

## Root causes
The main cause is the background merge, which combines older segment files on disk. It only starts once there are more than 10 segments, and the higher traffic now gets there within a few minutes. When the same key was in several segments, the merge often kept an older version and dropped the newer one, so later reads returned the old campaign list. It did this for two reasons:
- **Wrong merge algorithm:** it assumed each segment's keys were sorted, but they are stored in a HashMap, which has no order.
- **Wrong tie-breaker:** when two segments held the same key, it compared their positions as strings, so `"10" < "2"` and the older segment won.

Three smaller timing races could also return old data, all without a restart:
- **Writes landing in a table being flushed:** a write could go into the in-memory table just as it was being written to disk, and the check of whether a write was newer was not atomic.
- **Early acknowledgement:** the server sent HTTP 200 before the write was logged or readable.
- **Duplicate segment numbers:** the flush and the merge could both take the same segment number.

## What I changed
- **`MergeService.merge`, rewritten:** for each key, the version with the latest timestamp wins (on a tie, the newer segment wins). It reads each segment once in sequence through a buffered writer, so the merge does less I/O than before.
- **`LSMService.merge`:** merges a snapshot of the segment list and removes exactly those segments afterwards (by object identity).
- **`MemTableWrapper`:**
  - The swap to a new in-memory table now happens under a write lock; writes take a shared read lock.
  - Each write is a single atomic "keep the latest timestamp" update.
  - The flush check no longer delays the write's response.
  - A read whose segment file was just removed by a merge moves on to the next segment instead of failing.
- **`HttpHandler.handleUpdate`:** the 200 is sent only after the write is in the log and readable. This is non-blocking, and writes the server can't store (e.g. over 1000 bytes) now get a 500 instead of a false 200.
- **`SegmentService.getNewSegment`:** made `synchronized`, so segment numbers are unique.
- **`HttpRoutes` error handler:** defaults to status 500 when no code is set.

## Evidence
I used prodproxy to replay production-shaped traffic for 480 s at production's 300 req/s, with no restarts. A 120 s replay did not reproduce the problem, because the merge had not started yet.

| | Final check of every written key: stale / missing | Stale reads during the run | Errors | p50 / p95 / max latency |
|---|---|---|---|---|
| Before | **10,230** / 0 (of 102,673) | **180** | 0.1% | 1 / 1 / 17 ms |
| After | **0** / 0 (of 102,673) | 0 | 0% | 1 / 1 / 25 ms |

- The "after" log shows the new merge ran during the replay: `Merged 11 segments into segment-11 (69169 keys)`.
- The higher max (25 ms vs 17 ms) is one slowest request, not a trend.
- Latency is only reported in whole milliseconds, so I can't rule out a sub-millisecond cost from now waiting for the log write before replying.
- prodproxy did not save this fix to its project memory. It judged the case by my first, 120 s "before" run, which didn't show the problem, rather than the 480 s run that did. The record is in `.knowledge/lsmdb/quarantine` for someone to review.
- The fix has been verified only on the replica, not in production. Nothing is committed yet.

FIX_STATUS: confirmed