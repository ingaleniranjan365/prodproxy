The bidder was reading old campaign lists mainly because the background merge job kept the wrong version. I've fixed that and three related race conditions. In my reproduction the stale reads went from about 60% of ids to zero, and the server is not slower.

## Root causes
1. **The merge kept the older version of an id (main cause).** The merge job runs every minute and only does anything once there are more than 10 segment files. It assumed each segment's keys were stored in sorted order, but they are in a `HashMap`, so the order is effectively random. Duplicate ids were often not recognised as duplicates, and whichever copy was written last into the merged index won, often an older one. On top of that, when two segments held the same id, the tie-break compared segment positions as strings (`"10" < "2"`). So once there were more than 10 segments, an older segment could beat a newer one. More traffic means more segments and more merges, which is why this showed up after the traffic increase, with no deploy or restart.
2. **The flush and the merge could get the same segment number.** `SegmentService.getNewSegment()` wasn't synchronized, so both could append to the same segment file.
3. **Writes could be lost when the in-memory table was flushed to disk.** A write that landed in the table just after it had been saved to disk was then dropped from what reads could see (it survived only in the write-ahead log), so reads fell back to an older copy on disk. The "is this write newer?" check also wasn't atomic, so of two concurrent writes the older one could win.
4. **Smaller issues:**
   - A read that hit a segment file the merge had just deleted returned 404 instead of checking the merged segment.
   - A merge could get a higher segment number than a flush that was still finishing. That would make the merged segment count as newer after a restart.

## What I changed
- `MergeService.merge`: rewritten. For each id it keeps the record with the latest timestamp; on a tie the newer segment wins, which is the record reads returned before the merge. Output is written in sorted order through a buffered stream, and each segment file is opened once.
- `HeapElement`: the tie-break now compares numbers instead of strings.
- `SegmentService.getNewSegment`: now `synchronized`.
- `MemTableWrapper`:
  - The two table fields are now `volatile`.
  - A read/write lock makes sure no write can go into a table once it is being flushed. Writers share the lock; a flush holds it exclusively only to swap tables.
  - The newer-timestamp check is now atomic per id.
  - The check against older data uses the timestamps in the segment indexes instead of reading the record from disk.
  - A read whose segment file was just deleted carries on to the next segment.
- `LSMService.merge`: picks the segments to merge and takes its segment number while no flush is in progress. It only takes a number when it will actually merge.

## Evidence
I wrote a test program, `.scratch/Repro.java`. Sixteen threads each repeatedly rewrite their own set of 20,000 ids with increasing timestamps (160k writes), while merges run alongside. Then every id is read back and compared with the last acknowledged write.

| | Stale reads (3 runs each) | Write throughput |
|---|---|---|
| Original | 12,011 / 13,005 / 12,824 of 20,000 | 20–27k writes/s |
| Fixed | 0 / 0 / 0, nothing missing | 22–32k writes/s |

- **Isolating the cause:** with merges turned off, the original code showed 0 stale reads. That confirms the merge as the main cause in this test.
- **Not proven by a test:** the flush race (cause 3) never showed up in my runs. That fix rests on reading the code.
- **100k-id test:** with the fixed code, 300k writes produced 0 stale and 0 missing.
- **Read speed:** I ran both versions read-only against the same 100k-id data, which forces reads to go to disk. The median was about 160k reads/s fixed against 148k original, which is within the ±30% noise. With all ids in memory the fixed version was also at least as fast.
- **Real server:** a newer write wins, an out-of-order older write is ignored, and an unknown id returns 404.

The only edits are in `src/`. My test programs and data are in `.scratch/`.

FIX_STATUS: confirmed