I found and fixed four bugs. Two of them caused the missing frames. All tests below pass on the rebuilt server, and write throughput is unchanged.

## Root causes
1. **The server said OK before the write happened.** The write handler sent 200 OK straight away, before the value was logged or stored, and never checked whether the write later failed. Two effects:
   - **Frames that always come back empty:** any body over 1000 bytes (the documented limit and the size of a log slot) was rejected internally after the client already had its OK. So was an empty body. I reproduced this: a 1001-byte or 3000-byte PUT got 200, then the GET got 404.
   - A GET sent right after an OK could also miss the value because it wasn't stored yet. Retrying later worked.
2. **Rare permanent loss when the in-memory table is flushed to disk.** A write that grabs the in-memory table just as it is swapped out lands after the flush has already copied that table, and the old table is then discarded. Driving the table directly with 200,000 writes, all of which completed successfully, permanently lost 2 keys.
3. **The background merge often kept old values instead of the newest.** It needs each segment's keys in sorted order, but they come from an unsorted hash map, so whichever copy of a key it saw last won. After a merge, about 10% of keys returned an older value.
4. **Restart problems (already there, found while testing):**
   - When the write-ahead log is short, recovery read past its end and threw away everything still in memory.
   - When the log is long, recovery could put an older value in front of a newer one already on disk. About 15% of keys were stale after a restart.

## What I changed
- **`HttpHandler.java`:** the server only sends 200 once the value is logged and readable. Rejected writes now get an error instead of an OK: 413 for bodies over 1000 bytes, 400 for an empty body or a bad timestamp, 503 when memory is full, 500 for other failures. It also no longer passes each write through an extra worker thread.
- **`MemTableWrapper.java`:**
  - A read/write lock stops writes from landing in a table that is being flushed. It is held only for the table swap and the single map insert.
  - Concurrent writes to the same key keep the newest timestamp.
  - If a segment file is deleted mid-read, the read falls through to the next segment that has the key.
  - After recovery, any key that a segment already holds with a newer timestamp is dropped from memory.
  - I removed `persistCopy`, which was unused and had the same race.
- **`MergeService.java`:** rewritten to keep the newest timestamp per key (the newer segment wins ties). It reads each source segment once and writes through one buffered stream.
- **`SegmentService.java`:** segment numbers are handed out under a lock, so a flush and a merge can't get the same number.
- **`LSMService.java`:** the merge picks its segment number before choosing which segments to merge, so the order on restart matches the order at runtime.
- **`StateLoader.java`:** recovery reads only as much log as exists, and one unreadable record no longer wipes out the whole recovery.

## Evidence
| Test | Before | After |
|---|---|---|
| Bodies over 1000 bytes, or empty | 200 OK, then 404 | 413 / 400 |
| Flush race (200k writes, flush every 100 entries) | 2 keys lost | 0 lost in 3 runs (600k writes) |
| 120k writes, 30k keys | 1 stale | 30,000/30,000 correct |
| 160k writes with a merge, checked immediately and after the merge | about 10–14% stale | 80,000/80,000 correct both times |
| Restart, long log | (stale after my first round of fixes) | 80,000/80,000 correct |
| Restart, short log | memory contents lost | 3,000/3,000 correct |
| Unusual ids (`a/b`, `ünï`, `a%b`, 300 characters…) | — | all read back right after the PUT |
| Write throughput, alternating A/B runs | 2427/s and 2902/s | 2300/s and 2972/s (within noise) |

The merge should also be faster, since it no longer reopens files for every key, but I didn't time it separately.

## Notes
- **Decision for you:** frames over 1000 bytes are now rejected with 413 rather than stored, because 1000 bytes is the documented API limit and the size of each log slot. If your batch job legitimately sends bigger frames, the log format needs to change to support them; I can do that if you want. Until then, check the batch job's logs for 413 responses to see which frames are affected.
- Not fixed: log recovery takes each record's key from the `id` field in the JSON body, not from the URL. If the two ever differ, a restart files that record under a different key.
- Scratch files (test scripts, test data, and a build of the original code) are in `.scratch/`. Deleting it needed an approval I couldn't get, so please run `rm -rf .scratch` yourself. Nothing is committed.

FIX_STATUS: confirmed