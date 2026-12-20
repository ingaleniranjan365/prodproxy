The missing frames are fixed. In a production-shaped replay, the fixed build lost 0 of 9,081 acknowledged frames, against 276 before, at the same speed.

## Root causes

1. **Large frames were acknowledged, then thrown away.** The write-ahead log stored each record in a fixed 1000-byte slot and rejected anything bigger. Production payloads reach about 3.9 KB (p99 is 3,094 bytes), so about 3% of frames hit this. The rejection happened in a background task that nobody waited for, and the HTTP handler replied 200 before the write even ran. The client got OK, nothing was stored, and every later read returned 404. This accounts for the ~3% missing in production (528 missing reads).
2. **Other ways an acknowledged write could be lost.** I found these reading the code and fixed them too:
   - Writes that landed during a memtable flush could go into the table being flushed and disappear.
   - After a restart, the WAL reader recovered nothing when the WAL held fewer than 30,000 records, so unflushed writes were lost.
   - The merge assumed sorted keys, but the segment indexes are unsorted, and it compared segment positions as text ("10" sorts before "2"), so it could keep an older version of a key.
   - Index and config files were written in place, so a kill mid-write could leave a truncated file and make segments disappear on restart.
   - A read racing a merge could return a false 404.

## What I changed

All changes are under `src/main/java`; I didn't touch `.prodproxy/answers.yaml` or anything outside this folder.
- **New `service/WriteAheadLog.java`:** WAL records are now variable-length with a checksum. The log starts a new file for each memtable and deletes the old files only after that memtable is safely written to a segment. The 1000-byte limit is gone; requests over 16 MB get 413.
- **`MemTableWrapper`:** each write goes to the WAL and the memtable before the call returns. A lock keeps writes from slipping into a memtable that is being flushed. Flushing runs on a background thread, and a failed flush keeps its WAL files. When checking timestamps on write, it reads only the index instead of the payload from disk.
- **`HttpHandler` / `HttpRoutes`:** 200 is sent only after the write has succeeded; failures return 413, 503 or 500 instead of a fake OK.
- **`MergeService` / `LSMService.merge`:** the merge keeps the newest version of each key and writes keys in sorted order. It coordinates with flushes so segment numbering stays correct after a restart. Old segments are deleted only after the merged one is visible to readers.
- **`FileIOService`, `StateLoader`, `LSM`, `SegmentService`:** index, segment and config files are written to a temp file and renamed into place. Recovery replays the WAL with the same newest-timestamp-wins rule as live writes. An existing old-format `data/wal` is still read on the first start after upgrading.

## Evidence

| Same production-shaped replay (prodproxy, 120 s) | Before | After |
|---|---|---|
| Missing reads during the run | 30 | 0 |
| Final check of all acknowledged keys | 276 of 9,081 missing | 0 missing, 0 stale |
| Errors | 0.2% | 0% |
| Latency p50 / p95 / max | 1 / 2 / 109 ms | 1 / 2 / 35 ms |

- **Direct probe:** a 2,000- and a 3,900-byte frame got 200 and then 404 before the fix; after it, both read back in full.
- **Restart stress test** (my own script, fixed build only): 233,544 acknowledged writes at 32 concurrent writers, with 2 SIGKILLs and 2 SIGTERMs. 0 of 20,000 keys were missing and 0 were stale. The log shows nine restarts recovering their unflushed writes and two merges (15 and 21 segments) during the test.

Things to know:
- **No baseline for the restart test.** You declined `git stash`, so I couldn't run the stress test on the old code. The restart and merge fixes rest on the code analysis, plus the clean result on the new code.
- **Disk format change:** new WAL files live in `data/wal.d/`, and the old `data/wal` is deleted after its contents are flushed. Rolling back to an older build after that would lose unflushed writes.
- **Durability:** like the old code, there's no fsync. Data survives process kills but not power loss.
- **Leftovers:** my probe and stress scripts are in `.scratch/`, untracked; delete it if you don't want them.

Nothing is committed.