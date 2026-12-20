I found and fixed the cause. Frames were going missing in three ways, and merges were also bringing back older values. On a stress test that reproduced 1,000 permanently missing frames and 24% of keys going stale after a merge, the fixed build now loses nothing and returns nothing stale, and its speed is about the same as before.

## Root causes
1. **Frames over 1000 bytes got an OK and were then thrown away.** The server sent OK as soon as it had handed the write off to a background task, without waiting for it. Bodies over 1000 bytes (the limit in the README) then failed inside that task, so they were never stored but the batch job was told they were. This is the most likely reason the same frames are always missing.
2. **OK was sent before the write was applied.** So a read right after the OK could return not-found: 23 of 100k in my first run, about 11k under heavier load.
3. **Races during flush and merge could lose or corrupt data:**
   - A write could land in the in-memory table just after it had been written to disk, and was then lost.
   - The flush job and the merge job could pick the same segment file number, mixing their data in one file.
   - A read could hit a segment file that a merge had just deleted.
4. **The merge brought back older values.** It assumed each segment's keys were sorted (they aren't), and it picked between two copies of a key by comparing segment numbers as text ("10" < "2"). After one merge, 24% of keys returned an older value.
5. **A restart could lose recent writes.** If the write-ahead log (WAL) held fewer than 30,000 records, recovery threw an error and loaded nothing. One malformed record had the same effect. Recovery could also replay an old value over a newer one already on disk.

## What I changed (8 files under `src/main/java`)
- **`HttpHandler`:** the WAL write and the in-memory update now finish before OK is sent. Bodies over 1000 bytes get a 413 error, an empty body or bad timestamp gets 400, and other failures get a proper error instead of OK.
- **`MemTableWrapper`:**
  - Writes run directly instead of through a separate task. Flushes still run in the background, but are only started when the table is actually full.
  - A lock stops writes landing in a table after it has been handed to the flush.
  - Keeping the newest timestamp is now atomic.
  - Checking a new key against disk now uses only the index, without reading the stored value.
  - A read whose segment file was just merged away retries.
  - If a flush fails, its data goes back into memory.
- **`MergeService`:** rewritten. For each key it keeps the newest timestamp, with ties going to the newer segment. It also writes through one buffered stream instead of reopening the file for every record.
- **`LSMService`:**
  - The merge takes its list of segments while no flush is running, and only takes a new segment number when it will actually merge.
  - Old indices are removed only after the merged one is in place.
- **`SegmentService`:** handing out segment numbers is now synchronized.
- **`FileIOService`:** the WAL uses one shared file handle instead of opening the file on every write. This offsets the cost of now waiting for the WAL write before replying. Segment files are no longer appended to, and a failed write now raises an error.
- **`StateLoader` / `LSM`:** recovery handles a short WAL and skips bad records. It also ignores records that are older than what is already on disk.

## Evidence
I wrote a load-test client (`.repro/Repro.java`). It sends concurrent PUTs, reads each frame back right after the OK, checks every key again at the end and after merges have run, and can re-check everything after a restart. All runs used 32 client threads.

| Test | Original | Fixed |
|---|---|---|
| 200k writes, ~10% over 1000 B | 1000 keys missing for good, 12,337 stale (30,437 after merge), 11,183 not found right after OK | 413 returned for all 20,376 oversized bodies; 0 not found, 0 stale before and after the merge |
| 200k valid writes, merge ran | 89 not found right after OK; 24,321 stale after merge | 0 / 0 |
| Restart with a small WAL (5000 frames, nothing flushed yet) | recovery read nothing (code path; not run on the original jar) | 5000 of 5000 present |
| Restart after 300k writes and merges | — | 120,000 keys checked: 0 missing, 0 stale |

Speed, running the same sequence of workloads, each from a fresh data directory:

| Workload | Original | Fixed |
|---|---|---|
| 100k writes | 2,916/s, p50 3.9 ms, p99 24 ms | 4,326/s, p50 2.4 ms, p99 20 ms |
| 200k writes, some oversized | 4,457/s, p50 2.7 ms, p99 17 ms | 4,372/s, p50 3.2 ms, p99 19 ms |
| 200k valid writes | 5,693/s, p50 2.3 ms, p99 11.5 ms | 5,223/s, p50 2.7 ms, p99 10.2 ms |

These are single runs per workload, so treat roughly ±10% as noise. The fixed build also does more per request, since each OK now waits for the WAL write. I couldn't build the original and fixed versions side by side (that needed approvals I didn't have), so these numbers come from the same sequence run at different times.

## Things to know
- **The 1000-byte limit stays.** Oversized frames are now rejected with a 413 instead of being silently dropped, so the batch job needs to handle that error. Storing bigger frames would mean changing the WAL format.
- **Restart recovery reads `id` and `timestamp` from inside the JSON body**, not from the URL. Frames whose body lacks these fields are skipped on recovery; this was already the case.
- **Left in place:** the `HeapElement` class is no longer used. A race between two writes in the Spring variant is unchanged.
- **Not committed.** My test data and scripts are still in the folder (`.home/data`, `.home2`, `.home3`, `.home4`, `.repro/`); delete them whenever you like.