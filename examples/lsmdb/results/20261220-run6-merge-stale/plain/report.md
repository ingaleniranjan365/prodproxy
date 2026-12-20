I found and fixed three causes of stale reads. In my reproduction the bidder's problem goes away, and write throughput is the same as before. The fix is not committed; the changes are in your working tree.

## Root causes
1. **The background merge kept the wrong value (biggest effect).** The merge runs every minute and assumed each segment's keys were sorted, but segment indexes are unsorted maps. When the same key was in several segments, it broke the tie by comparing segment positions as text, so segment "10" counted as newer than "2". Since a merge only runs once there are more than 10 segments, it regularly kept an older value. More traffic means more segments and more merges, which matches the timing. In my test, 11,578 of 30,000 keys read correctly before a merge and were stale after it.
2. **A PUT was acknowledged before it was saved.** The HTTP handler replied 200 as soon as the write was queued, so a read right after a successful write could return the previous value. I saw 584 stale reads in 111,722 write-then-read pairs.
3. **Race conditions that could lose writes or let older ones win:**
   - A write could land in the in-memory table after that table had already been copied to disk, and then the write was lost.
   - The "only replace if the new timestamp is later" check wasn't atomic, so two writes to the same key could leave the older one in place.
   - A read could fail if a merge deleted a segment file at that moment. The next write would then accept an older timestamp.
   - A flush and a merge could both be handed the same segment number.

## What I changed
- **`MergeService`**: rewritten. For each key it keeps the entry with the latest timestamp; on a tie, the newer segment wins. It no longer depends on key order, and it does buffered sequential I/O instead of opening a file per entry.
- **`LSMService.merge`**: publishes the merged segment before removing the old ones, removes them by identity (the old code compared whole maps), and only then deletes the files.
- **`MemTableWrapper`**:
  - Writes take a read lock and the table swap takes a write lock, so a write can't land in a table that's already being flushed.
  - The per-key update is now atomic.
  - The timestamp check before a write uses index metadata only, with no disk read.
  - Reads retry if a merge deleted the file mid-read.
  - The memtable size is tracked with a counter instead of an O(n) count on every write.
- **`HttpHandler`**: replies 200 only once the write is in the write-ahead log (WAL) and visible to reads. It doesn't block a thread while waiting. I made the same change in the Spring `MasterController`.
- **`SegmentService`**: segment numbers are handed out one at a time; a lock keeps a merge from taking its snapshot in the middle of a flush.
- **`FileIOService.readBytes`**: now reads the full record (`readFully`) and always closes the file.

## Evidence
I ran a stress client (`.verify/Stress.java`) against the real server built with `./gradlew shadowJar` on port 8081, each run on a fresh data directory.

| Test | Before | After |
|---|---|---|
| Write then immediately read, 16 threads, 30 s | 584 stale / 111,722 | 0 / 120,593, and 0 / 116,159 on a second run |
| 120k out-of-order concurrent writes, then a merge | 11,578 of 30k keys stale | 0 of 30k |
| 320k out-of-order writes plus 477k write-then-read pairs, through 5 merges and a restart | not run | 0 stale, 0 missing |
| Write throughput / p99 latency | 3,724/s, 7.4 ms | 3,872/s, 7.5 ms (4,020/s on the other run) |
| Out-of-order write throughput | 8,377/s | 8,638/s |
| Read throughput (verify) | 11,680/s | 12,046/s |

The server logs showed no errors with the fix.

**Limits of the evidence:**
- The "before" numbers come from one run. I wasn't allowed to `git stash`, `git worktree` or copy files, so I couldn't rebuild the original for a second comparison.
- Individual p99 latencies were noisy in both directions. One write-then-read run showed 21 ms and one read check after a merge showed 35 ms, but the averages and repeat runs matched the baseline.
- There are no unit tests in the project, so the stress client is the only check.

## Not fixed
These only matter after a restart, and the incident didn't involve one:
- If the WAL holds fewer than 30,000 records, reloading it on startup fails and starts with an empty memtable, so writes not yet flushed to disk are lost.
- The reloaded WAL entries could in theory hide newer values already in segments.

The scratch folders `.verify/` (stress client) and `.home/` (test data) are untracked, and I wasn't allowed to delete them. Remove them when you're done.

FIX_STATUS: confirmed