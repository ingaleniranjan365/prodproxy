I found the causes, fixed them, and measured on this machine that reads are now correct, disk use stays bounded and throughput is a bit higher. The changes are uncommitted.

## Root causes

1. **Merges kept the wrong value (stale reads).** The merge assumed each segment's keys were sorted, but they're stored in a `HashMap`, so keys came out in random order. When the same key appeared in several segments, the tie was broken by comparing segment numbers as text ("10" sorts before "2"). That only matters once there are more than 10 segments, which is exactly when a merge runs. The merged segment ended up with older values, duplicate entries, and was about 2.5× larger than it should be.
2. **Restart put old values back (stale or empty reads).** On startup the server read the last 30,000 write-ahead-log records into memory without checking them against newer data already on disk, so old values shadowed newer ones. If the log was shorter than 30,000 records, the read failed and nothing was recovered at all.
3. **The write-ahead log was never trimmed (disk growth).** Every write was appended to one `wal` file forever, including writes that were rejected for being older. The duplicate-filled merged segments added to the growth.
4. **Concurrency bugs that lose or corrupt writes:**
   - A write could land in the in-memory table just after it had been saved to disk, and be lost.
   - The "is this newer?" check and the insert weren't atomic, so concurrent writes to the same key could leave the older value.
   - The flush and the merge job could both get the same segment number and write into the same file.
   - A read could hit a segment file that a merge had just deleted, and come back empty.
   - PUT returned 200 before the write was applied, so an immediate GET could miss it.

## What I changed (8 files under `src/main/java`)

- **`MergeService`:** rewritten. For each key it keeps the value with the latest timestamp (ties go to the newer segment), writes it once, and reads each source file sequentially.
- **`MemTableWrapper`:**
  - The check-and-insert is now atomic.
  - A flush swaps the in-memory table briefly under a lock, so no write can be lost in between.
  - Flushing runs on a background thread.
  - The "is this newer?" check now uses the in-memory indexes instead of reading the value from disk.
  - A read retries if a merge deleted the file under it.
  - PUT returns only once the write is applied.
- **Write-ahead log (`FileIOService`):**
  - It's now split into numbered files (`wal-N.log`), kept open for appending.
  - Each flush starts a new file and deletes the old ones once the segment is saved.
  - Only accepted writes are logged.
  - Index files are written to a temp file and renamed, so a crash can't leave a half-written one.
- **Startup (`StateLoader`):**
  - It replays every log file through the same timestamp check, saves the result as a segment, then deletes the logs.
  - An existing old-style `wal` is replayed in full, which also recovers values that the old merges threw away.
  - It loads indexes by listing the directory and removes segment files left behind by a crash.
  - It never reuses a segment number already on disk.
- **Smaller fixes:**
  - Getting a new segment number is synchronized (`SegmentService`).
  - The merge removes and deletes its source segments safely (`LSMService`).
  - An oversized body now returns 413 instead of a silent 200 (`HttpHandler`).

## Evidence

I tested with a Python load script against the real server (port 18081, merge every 10 seconds) on the same machine, using the same workload for both builds. Over three rounds it wrote 100k, then 240k, then 240k values in random timestamp order, with 16 parallel clients and a 256 MB heap. The script records the expected latest value per key and checks every one.

| | Original | Fixed |
|---|---|---|
| After first merge | 10,902 / 30,000 stale | 30,000 / 30,000 correct |
| After crash and restart | 21,953 / 30,000 stale | 30,000 / 30,000 correct |
| Log size | 345 MB → 574 MB, still growing | about 2–60 MB, trimmed at each flush |
| Data on disk at the end | about 620 MB | about 21 MB (≈ size of the live data) |
| Write rate, rounds 1–3 | 4,084 / 3,834 / 3,715 per sec | 4,529 / 4,695 / 5,077 per sec |
| Read rate | 5,063–6,130 per sec | 5,183–5,956 per sec |

- **Under load:** reads ran continuously while writes, flushes and a 12-segment merge happened. No key ever came back missing, and afterwards all 70,000 keys were correct.
- **Upgrade:** I ran the fixed build on a generated old-style 80,000-record `wal` (10,000 keys). It recovered 10,000 / 10,000 correctly, flushing during replay, and deleted the old file.

A few limits on that evidence:
- The original numbers come from my first run, not a back-to-back rerun, because rebuilding overwrote the original jar and copying it needed approval I didn't have.
- I couldn't send the oversized-PUT request (curl needed approval), so the 413 response is untested.
- Data already damaged by the old merges can only be recovered if the old `wal` file still exists.
- The first startup after upgrading will take longer, because it replays the whole old log.
- Durability is the same as before: there is no fsync, so a power loss can still drop the latest writes.

`entity/merge/HeapElement.java` is no longer used, but deleting it needed approval, so it's still there. The `.work/` folder holds my test scripts and data and can be deleted.

FIX_STATUS: confirmed