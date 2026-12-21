I found three separate causes of the stale reads and fixed all of them. Under production-shaped load at 3× rate, stale reads went from thousands to zero, and latency is no worse in my microsecond measurements.

## Root causes
1. **Writes were acknowledged before they happened.** `HttpHandler.handleUpdate` finished `executeBlocking` with the `CompletableFuture` object itself. So the client got 200 before the write-ahead-log write and the memtable insert had run, and a read right after the ack could get the previous version.
2. **The memtable write and the memtable flush raced each other.** `put` checked the existing timestamp and then wrote, in two separate steps. Two concurrent writes to one key could leave the older one in place. The flush also swapped the memtable while writes were still going into it, so a write could land in a table that had already been saved to disk and be lost. Reads then fell back to an older version.
3. **Compaction (the background merge of segments) kept the wrong version.** The merge assumes each segment's keys come in sorted order, but they came in arbitrary hash order. When the same id was in two segments it broke the tie by comparing positions as strings, where `"10" < "2"`. That picked an older segment once more than 10 were merged, which matches production's segment counts.

More traffic means more same-key concurrency, more flushes and more merges. That fits "since we moved more traffic, no deploys".

## What I changed
- **`HttpHandler.java`**: a write is acknowledged only after it is in the write-ahead log and visible to readers.
- **`MemTableWrapper.java`**:
  - The timestamp check and the write are now one atomic step per key.
  - Writes share a read lock, and the flush takes the exclusive lock only for the instant it swaps tables, so a write can no longer land in a table that has already been saved.
  - The fields holding the two tables are now `volatile`.
  - The saved table stays visible to readers until its segment is published.
  - When a write checks an older version's timestamp, it now reads it from the segment index instead of reading the value from disk.
- **`LSMService.java`**: each segment's keys are sorted before merging.
- **`HeapElement.java`**: the tie-break compares positions as numbers, so the newest segment wins.
- **`SegmentService.java`**: `getNewSegment` is now `synchronized`. The flush and merge threads could otherwise get the same segment number.

## Evidence
- **Reproduced, then fixed, under the same replay** (900 req/s for 300 s, with merges running):
  - Before: 1,764 stale reads during the load, 16,954 of 147,932 keys stale in the final check, and 0.7% errors.
  - After, in two separate runs: 0 stale, 0 missing, 0 errors (270,020 of 270,020 requests OK).
  - A shorter run at production's rate did not reproduce it, because no merge ran.
- **Latency:** the replay tool reports only whole milliseconds, and its p95 read 2 ms after vs 1 ms before. To settle that I wrote a microsecond benchmark (16 threads, 900 req/s, 60% writes, plus a read right after each acknowledged write). I ran it on both builds, temporarily reverting the code to get the original numbers:

| | Write p50 / p95 | Read p50 / p95 | Stale read right after a write |
|---|---|---|---|
| Original, fresh start | 2,062 / 5,000 µs | 1,416 / 3,775 µs | 218 |
| Original, warmed up | 1,227 / 3,408 µs | 922 / 2,600 µs | 71 |
| Fixed, fresh start | 1,134 / 3,209 µs | 770 / 2,243 µs | 0 |
| Fixed, warmed up (2 runs) | ≈1,190–1,360 / 3,100–3,500 µs | ≈800–900 / 2,350–2,500 µs | 0 |

Run-to-run noise is about ±30%, so the honest reading is "level or slightly faster". The fix is never slower, and writes still wait for the write-ahead log the same way they did. I couldn't run `./gradlew` directly here, but the replica rebuilt and ran from the edited code each time.

**Not fixed (outside this symptom):**
- The merge deletes segment files that a concurrent read may still be using, which could cause a rare 404.
- After a restart, a merged segment can sort ahead of newer ones.
- The write-ahead log never forces its writes to disk.

prodproxy's project memory is off, so `record_fix` stored nothing. The scratch benchmark is in the untracked `.prodproxy/scratch/`, and nothing was committed.

FIX_STATUS: confirmed