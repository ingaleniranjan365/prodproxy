## Report

**Root causes**
1. **Restarts wiped unflushed data.** On startup, WAL recovery always tried to read a fixed 30,000 records × 1,004 bytes. If the WAL was shorter, it threw `EOFException` and the error handler fell back to an empty memtable. Production shows the same pattern: one `EOFException` at the first restart, then 1,129 `ElementNotFoundException`s. Recovery also read misaligned records when the last record was cut short by a kill.
2. **Writes were acknowledged before they happened.** `insert` returned a CompletableFuture that nobody waited on, so the 200 went out before the WAL write and memtable put. A kill lost acknowledged writes, and an immediate read could return the older value.
3. **Races and a broken merge served stale versions.**
   - The timestamp check and the put weren't atomic, and the memtable swap could drop writes that arrived during a flush.
   - `getNewSegment` wasn't synchronized, though both the flush and merge threads call it, so two segments could get the same file, appended to each other.
   - The merge assumed keys were sorted, but they came from a HashMap, and it broke ties by comparing segment positions as strings ("10" sorts before "2").
4. **Disk growth.** The WAL was never truncated, and every record was padded to 1,004 bytes (typical payloads are about 330).

**What I changed** (all under `src/main/java/com/lsmdb/`)
- **New `WriteAheadLog`:** numbered `wal-N` files that rotate at each memtable flush. A file is deleted once its data is safely in a segment and index. Records are variable-length with a checksum, and a cut-short record at the end is ignored. The old `wal` file is still replayed on startup and deleted after the first flush.
- **`MemTableWrapper`:**
  - A write is acknowledged only after the WAL append and memtable put are both done.
  - A per-key lock makes check, append and put one atomic step, and writes with older timestamps are no longer logged.
  - A read/write lock covers the memtable swap; the flush runs on a background thread.
  - The timestamp check now reads it from the segment index instead of reading the payload from disk, so writes don't do extra disk reads.
- **New `SegmentRegistry`:** readers search a fixed snapshot of the segment list, so a merge can't make a reader skip the newer version and find an older one. If a merge deletes a file mid-read, the read retries.
- **`MergeService` and `LSMService.merge`:** the merge keeps the newest timestamp per key (ties go to the newest segment), writes through a buffer, and swaps in the result in one step.
- **`SegmentService`:** `getNewSegment` is synchronized.
- **`FileIOService`:** segment files are overwritten, never appended. Index and config files are written to a temp file and renamed.
- **`StateLoader` and `LSM`:** startup cleans up files left by a crash. Recovered WAL entries that a segment has already superseded are dropped.

**Evidence**

prodproxy replay, 300 s at production rate, with the same scripted SIGTERM and kill -9 restarts each time:

| | before | after |
|---|---|---|
| Stale reads during load | 382 | 0 |
| Missing reads during load | 1,154 | 0 |
| Final check of every acknowledged key | 2,075 stale, 5,114 missing (of 15,426) | 0 stale, 0 missing (of 15,438) |
| Latency p50 / p95 | 1 / 2 ms | 1 / 2 ms (unchanged) |
| Max latency | 148 ms | 109 ms |
| Data on disk at end of run | 26.6 MB (24 MB of it WAL) | 8.1 MB (2.9 MB WAL) |

- **Old-format migration:** I started the fixed build on the "before" data. All 15,426 keys came back with their latest version, and the old `wal` file was removed after the first flush.
- **Merges:** the replay never builds up enough segments to trigger a merge, so I ran my own stress test (`scratch/stress.py`). It ran 16 threads over 30,000 keys with out-of-order timestamps for about 6 minutes, with four kill -9 or SIGTERM restarts. During the run there were 0 stale and 0 missing read-after-write results. A merge ran under load (11 segments into 1), and the final checks after the load and after a last kill -9 found 0 of 30,000 keys wrong.
- **prodproxy's verdict:** `record_fix` stored this as "not_fixed". Its rule compares overall error rate, which fell from 6.8% to 1.4% but isn't zero. All of the remaining 1.4% are connection errors while the replica is down during the scripted restarts (429 after, 512 before). They aren't failed or wrong responses.

**Caveats**
- The merge has only been tested in my own stress test, not in the prodproxy replay.
- There's still no fsync, same as before. Data survives a process kill or OOM kill, but not a power loss or OS crash.
- `scratch/` (my test script and test data folders) is still in the repo. Deleting it needed approval I didn't have, so please remove it.

FIX_STATUS: confirmed