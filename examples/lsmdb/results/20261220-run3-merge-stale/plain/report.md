I fixed it. The stale reads came from three separate bugs in LSM-DB, all of which get worse as traffic grows. After the fix, a 200-second load test showed zero stale reads, and the server handled about 29% more writes per second (10.2k against 7.9k).

## Root causes
1. **Writes were acknowledged before they were applied.** `MemTableWrapper.persist` handed the WAL write and memtable update to `ForkJoinPool.commonPool()` and returned the future right away. The HTTP handler then sent `200` without waiting for it. So a read sent just after the batch job's acknowledged write could see the previous value. The more traffic, the longer that shared pool's queue, and the bigger the window.
2. **Writes could be lost during a memtable flush.** The memtable fields weren't `volatile`, nothing coordinated the swap with writers, and the "keep the newest timestamp" check wasn't atomic. A write could land in a memtable after it had been flushed to disk; it was then dropped, and reads fell back to an older value in an older segment.
3. **Segment merges kept the wrong value.** This is the big one. The merge job runs every minute once there are more than 10 segments, and it had two bugs:
   - It assumed each segment's keys came out in sorted order, but they're stored in a `HashMap`, which has no order.
   - When two segments held the same key, it compared their positions as text, so segment "10" counted as newer than segment "2".

   In a direct test, one merge left 2,485 of 3,000 keys returning an older value. More traffic means more segments, so merges happen more often. This also explains why the problem appeared with no deploys or restarts.

A smaller related bug: the flusher and the merge job could both get the same new segment number.

## What I changed (4 files under `src/main/java/com/lsmdb/`)
- **`entity/MemTableWrapper.java`**
  - Writes now go to the WAL and memtable on the request's worker thread, so the `200` is only sent after the write is readable. `insert` still returns a `CompletableFuture`, already complete, so other callers compile unchanged.
  - The memtable swap is guarded by a read/write lock: many writes can run in parallel, and the swap briefly blocks them. The newest-timestamp check is now one atomic `compute` per key, and checking older data reads only the index timestamp, not the disk.
  - Fields are `volatile`. Flushing runs on one dedicated thread, and memtable size uses a counter instead of `ConcurrentSkipListMap.size()`, which counted every entry on every write.
  - Reads retry once if a merge deletes a segment file mid-read.
- **`service/MergeService.java`**: rewritten. For each key it keeps the record with the latest timestamp (ties go to the newer segment) and writes them out in sorted order through one buffered stream. The old code opened files once per record.
- **`service/FileIOService.java`**: the WAL uses one append-mode `FileChannel` kept open, instead of opening and closing the file on every write.
- **`service/SegmentService.java`**: `getNewSegment()` is now `synchronized`.

## Evidence
Load test: one thread plays the batch job, writing new campaign-list versions and reading each one back right after the `200`. Another plays the bidder, repeatedly re-reading all 200 campaign keys. 16 other threads write filler keys to force flushes and the minute-ly merges. 200 seconds per run, same machine:

| | Before | After |
|---|---|---|
| Stale read right after an acknowledged write | 172 | **0** |
| Stale reads in the bidder's sweep | 4 | **0** |
| Writes per second | 7,944 | **10,188** |
| Average write latency | 2.01 ms | **1.57 ms** |
| Bidder reads completed | 93k | **129k** |

In the fixed run, merges completed under load (segments 0–246 were merged and deleted) with no errors. In the baseline run, the first merge was still going when the test ended. A separate merge test of 12 segments found 2,485 of 3,000 keys stale before the fix and 0 after.

## Things to know
- An oversized payload (over 1,000 bytes) now gets an error response. Before, it got a `200` and was silently dropped.
- **Not fixed, only matters after a restart:** WAL replay can load values older than what's already in segments. And after a restart, a merged segment can be treated as newer than segments it didn't include, because ordering goes by segment number. Neither applies to this incident.
- **Cleanup needed:** I couldn't delete test files without your approval. `.scratch/` holds the two test programs plus about 2 GB of test data, and `.home/data` holds the baseline run's data. Both are untracked and safe to delete. Nothing has been committed.
