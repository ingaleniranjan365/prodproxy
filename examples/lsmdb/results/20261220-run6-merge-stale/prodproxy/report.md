I reproduced the stale reads, fixed them, and on the same 9-minute production-shaped replay they went from 7,187 to zero. Latency stayed the same.

## Root causes
1. **The segment merge kept old versions (biggest cause).** The background merge assumed each segment's keys were sorted, but segment indices are `HashMap`s. It also ranked segments by comparing their positions as text, so segment "10" counted as newer than segment "2". A merge only starts once there are more than 10 segments, which is exactly when that comparison goes wrong. The result: the merged segment often held an older version of a key and dropped the newer one. More traffic means segments fill faster and merges run more often, which fits "since we moved more traffic".
2. **Writes were acknowledged before they were applied.** `HttpHandler.handleUpdate` passed the insert's `CompletableFuture` itself to `executeBlocking`, which never waited for it. The 200 went out before the write reached the in-memory table, so a read right after the ack could still get the previous version.
3. **Concurrency races in the in-memory table:**
   - A write that raced the table flush could land in a table that had already been written to disk and was then thrown away, so the write was lost.
   - Each write checked the stored timestamp and then wrote, as two separate steps. Two concurrent writes to one key could both pass the check, and the older one could end up stored.
   - The flush and the merge could both get the same segment number and write into the same file.

## What I changed (all under `src/main/java`)
- **`MergeService.merge`:** rewritten. For each key it keeps the version with the newest timestamp (the newer segment wins a tie), reads each source segment through one open file, and writes the output through a buffered stream.
- **`HttpHandler.handleUpdate`:** replies only once the write is in the write-ahead log and visible to readers. Failures now come back as errors instead of a silent 200.
- **`MemTableWrapper`:**
  - Writers take a shared lock, and the flush takes it exclusively only for the moment it swaps tables.
  - Each write is one atomic step on the key, so the newer timestamp always wins.
  - The table fields are `volatile`.
  - The flush runs in the background, so a write's reply no longer waits for it.
  - A segment read retries if a merge has just deleted the file.
- **`SegmentService.getNewSegment`:** synchronized.
- **`LSMService.merge`:** takes a segment number only when it actually merges, and removes the merged segments by identity instead of comparing their whole index maps.
- **`FileIOService.readBytes`:** uses `readFully` so a read can't come back short.

## Evidence
I replayed production-shaped load in prodproxy at production's rate (300 requests/s, 162,000 requests over 540 s), then read back every acknowledged key. A 90-second run showed nothing, because it takes about 7 minutes to collect enough segments for a merge.

| | stale during load | stale in final check | missing | errors | p50 / p95 |
|---|---|---|---|---|---|
| Production | ~6% of reads | – | 0 | 0 | 0.8 / 1.1 ms |
| Before | 237 | 6,950 of 111,001 | 0 | 0.1% (the stale reads) | 1 / 2 ms |
| After | 0 | 0 of 111,000 | 0 | 0 | 1 / 2 ms |

- **The merge path was exercised:** in the "after" run a merge combined segments 0–11 into `segment-12` (24 MB, at 10:04 UTC). Every read after that was correct.
- **No slowdown:** latency percentiles and throughput are the same. Flushes still happen about every 29 s. The replica logged no new exceptions.

**Limits of the evidence:**
- I didn't measure how much each fix contributed on its own. The 6,950 stale keys found after the load stopped can only come from lost writes or bad merges. The early ack can only explain some of the 237 seen during the load.
- There are no unit tests. The proof is the end-to-end replay.
- Saving the fix to prodproxy's memory (`record_fix`) failed because project memory is turned off for it.

**Still open (not fixed):** after a restart, the startup code loads segments by descending number. The merged segment gets the highest number, so it would hide newer segments. That would cause stale reads after a restart, which wasn't part of this incident.

FIX_STATUS: confirmed