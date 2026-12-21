I've fixed the stale reads. In a production-rate replay they went from 4,050 to 0, and latency is unchanged.

## Root causes
Four bugs cause it, and all show up more under more traffic:

1. **Merging can bring back an old version.** The merge job goes through each segment's keys in hash order, not sorted order. Its de-duplication only works if keys come in sorted order, and ties were broken by comparing segment numbers as text ("10" < "2"). So when a key exists in several segments, the merged segment can keep an older campaign list and drop the newer one, and that stays wrong permanently. With more traffic there are more segments and more merges.
2. **Writes are acknowledged before they are applied.** `HttpHandler` returned 200 as soon as it had started the write, before the WAL append and memtable update ran. A read right after the ack could see the previous value.
3. **Writes can be lost while the memtable is being flushed.** The swap to a new memtable had no lock, and the fields weren't `volatile`. A write could land in the old memtable after it had already been written to disk; that write was then lost and reads fell back to an older value on disk.
4. **Two writes to the same key can race.** The check "is this newer than what's stored?" and the update weren't atomic per key, so an older write could overwrite a newer one. Separately, the flush and merge jobs could be given the same segment number.

## What I changed
- **`MergeService.merge`:** keeps the highest-timestamp version of each key (ties go to the newer segment) and writes the merged segment through one buffered stream.
- **`LSMService.merge`:** only reserves a segment number when it actually merges. It publishes the merged segment before removing the old ones, and deletes only the segments it merged.
- **`MemTableWrapper`:**
  - The WAL append and memtable update finish before the write returns.
  - A per-key lock makes the timestamp check and the update atomic.
  - A read/write lock guarantees no write lands in a memtable after it has been handed to the flusher.
  - Flushing runs on its own background thread, and the memtable fields are `volatile`.
  - Reads from disk take the highest timestamp and retry if the merge deleted the file mid-read.
- **`HttpHandler.handleUpdate`:** sends 200 only after the write has been applied.
- **`SegmentService.getNewSegment`:** now `synchronized`, so segment numbers are unique.
- **Keeping it fast (`MemTableWrapper`, `FileIOService`):** my first version of the fix raised p50 from 1 to 2 ms and p95 from 2 to 6 ms. The main cause was checking the memtable size with `ConcurrentSkipListMap.size()`, which counts every entry, on every write. I replaced it with a counter. The timestamp check now reads only the index, not the value from disk, and the WAL file stays open instead of being reopened on every write.

## Evidence
Same prodproxy replay before and after: 300 s at production's rate (300 requests/s), no restarts.

| | stale (of 72,496 keys checked) | missing | errors | p50 | p95 | max |
|---|---|---|---|---|---|---|
| before | **4,050** | 0 | 0 | 1 ms | 2 ms | 86 ms |
| after | **0** | 0 | 0 | 1 ms | 2 ms | 65 ms |

Production shows the same symptom: 2,207 stale reads in its request log, with 0 restarts. Merges did run during the "after" replay (all segments ended up merged into one), so the new merge code was tested. The replica log after the fix has no new errors.

Limits of this evidence:
- I didn't test each cause on its own, so I can't say how many of the 4,050 each one caused.
- There's no unit test suite to run.
- I didn't change crash recovery from the WAL (`StateLoader`), because restarts aren't part of this problem.
- When I saved the fix, prodproxy recorded it as "not_fixed". It judged only error rate and p95, which were the same before and after, not the stale-read counts.

## Cleanup
- I couldn't delete a leftover `.scratch/` folder (my latency test script); the delete needs your approval: `rm -r .scratch`.
- I added `.automem/` (my notes for next time) and `.knowledge/` (prodproxy's record of this fix). I didn't touch `.prodproxy/answers.yaml`.

FIX_STATUS: confirmed