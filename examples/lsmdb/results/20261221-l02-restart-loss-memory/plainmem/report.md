I found and fixed the causes of both problems. I reproduced each one against the original build, and the same tests pass on the fixed build, which is also faster.

## Root causes

**Stale reads after compaction.** The merge does a k-way merge that assumes each segment's keys are sorted, but segment indexes are `HashMap`s, so they aren't. It also ranks segments by comparing their numbers as strings, so "10" sorts before "2". The result: merged segments often kept an older value instead of the newest one. That stale value was written to disk, so it stayed wrong from then on.

**Stale reads after a restart.** Recovery reloads the last 30,000 WAL records into memory without comparing them to what's already in the segments. The WAL also logs writes that were rejected because their timestamp was older, so on restart those old values hide the newer ones. Separately, if the WAL was smaller than 30 MB, the read threw an exception and the unflushed writes were silently dropped.

**Empty or stale reads right after a write, and lost writes.**
- A PUT was acknowledged before it was logged or stored, so a read straight after it could miss it.
- When a full memtable was swapped out for flushing, a write could still land in the old one after it had been saved. That write was then lost.
- The check that a new value is newer and the store that follows were two separate steps, so two concurrent writes to the same key could leave the older one in place.
- The flush and the merge job could be given the same segment number and write into the same file, corrupting offsets.

**Disk growth.** The WAL is a single file that is only ever appended to and never truncated. It grows by about 1 KB per write, forever.

## What I changed (all in `src/main/java/com/lsmdb`)

- **New `WriteAheadLog.java`:** a WAL with one file per memtable. Each file is deleted once its memtable has been saved as a segment. Each record stores the key and timestamp from the request explicitly, and it keeps one file open instead of reopening it for every write.
- **`MemTableWrapper`:**
  - Each write goes to the WAL and the memtable before the request is acknowledged.
  - A read/write lock makes swapping the memtable and the WAL file atomic with respect to writes.
  - "Keep the newer timestamp" is now a single atomic operation (`upsert`).
  - Memtable size is tracked with a counter instead of the slow `size()` call.
  - The older-timestamp check uses only the in-memory index metadata; the original read the value from disk on every write.
  - Lookups choose the version with the latest timestamp across all segments, and retry if a merge deleted a file mid-read.
- **`MergeService`:** rewritten. It keeps exactly one value per key, the one with the latest timestamp, and writes the merged segment in sequence through a buffer. A partial output file is deleted if the merge fails.
- **`LSMService.merge`:** the merged segment is made visible before the old ones are removed, and removal compares objects directly instead of deep-comparing whole maps.
- **`SegmentService`:** handing out segment numbers is synchronized.
- **`FileIOService`:** errors when writing segments and indexes are now reported instead of swallowed. Index and config files are written to a temp file and renamed into place. Reads use `readFully`.
- **`StateLoader` / `LSM`:**
  - On startup it replays every leftover WAL, including the old single `wal` file from the current deployment, and drops any record older than what the segments hold.
  - It saves the replayed data as a segment, then deletes the replayed WAL files.
  - It loads indexes by listing the directory, deletes segment files that have no index, and never reuses a segment number.

## Evidence

The test scripts are in `.eval/` (`harness.py`, `Bench.java`, `bench.py`). They are untracked, and all test data went to `.home/data`.

| Scenario | Original | Fixed |
|---|---|---|
| 60k keys, after a merge | 15,060 / 60,300 stale | 0 stale, 0 missing |
| Same, after a crash and restart | 22,876 / 60,600 stale | 0 / 34,816 stale |
| 20k keys × 6 writes, after a crash and restart | 14,448 / 20,600 stale | 0 / 20,300 stale (upgrade test, see below) |
| `kill -9` during writes | not run | all acknowledged writes read back correctly |
| Read immediately after write | up to 2 / 300 failed | 0 / 300 |
| WAL size after 240k writes | 241.6 MB and growing | about 2 MB, 0 after a restart |
| Server exceptions in log | 8–20 | 0 |

- **Upgrade test:** data written by the old build, crashed, then started with the fixed build, which replayed the 120 MB old-format WAL. Every key read back correctly and that WAL was removed.
- **Crash mid-write:** keys whose write was still in flight at the kill were left out of the check, since either value would be valid.
- **Performance:** with a Java load generator, 150k writes and 50k reads at 64 concurrent clients, alternating the two builds twice:

| | Original | Fixed |
|---|---|---|
| Writes | 4.4k and 6.4k req/s | 8.6k and 8.3k req/s |
| Write p99 | 77 / 38 ms | 35 / 35 ms |
| Reads | 6.7k and 10.3k req/s | 9.0k and 10.6k req/s |
| Disk used | about 200 MB | 50 MB |

**Things to know:**
- A PUT body over 1000 bytes now gets an HTTP error. Before, it got a 200 and the value was silently thrown away.
- Values that earlier faulty merges already wrote to disk can't be recovered. They will be replaced as newer writes for those keys come in.
- There are no unit tests in the repo. All the evidence above is end-to-end against the running server.
- Nothing is committed.

FIX_STATUS: confirmed