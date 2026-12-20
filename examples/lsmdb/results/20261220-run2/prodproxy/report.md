I fixed the stale reads, the missing reads and the disk growth. On the replica, under production-shaped load with the same rolling SIGTERM and SIGKILL restarts production sees, both kinds of bad read went to zero, the data on disk shrank by about 70%, and latency didn't change.

## Root causes
1. **Writes were acknowledged too early.** The handler returned 200 before the write had reached the WAL or the memtable. A read right after a write could miss it, and a restart lost acknowledged writes.
2. **Restart recovery was broken.** Recovery read only the last 30,000 fixed-size WAL records. When the WAL was smaller than that (about 30 MB), the read threw `EOFException` and every write not yet flushed to disk was lost. That is the `EOFException` in production's log, followed by 1,138 "not found" errors. When recovery did work, it replayed writes that had been rejected as older without checking timestamps, so they hid newer values in segments.
3. **Timestamp checks were racy and the merge was wrong.** The "keep only the newest timestamp" check wasn't atomic. A flush could lose writes that landed while it was swapping memtables. The merge assumed keys were sorted, but the index is a `HashMap`, and it broke ties with a text comparison ("10" < "2"). Both let older versions win.
4. **Disk growth:** the WAL was never truncated. Production has 69 MB of WAL against 32 MB of segments. Segment files left behind by crashes were never cleaned up either.

## What I changed (only under `src/main/java/com/lsmdb/`)
- **New `WriteAheadLog.java`:** one WAL file per memtable (`wal-<n>`), deleted once that memtable is safely on disk. Each record carries its id, timestamp and a checksum, so a half-written record at the end (after SIGKILL) is skipped. The file stays open instead of being reopened for every write.
- **`MemTableWrapper`:** a write is now in the WAL and readable before it is acknowledged. The timestamp check is atomic per key and uses only in-memory index data, which is cheaper than the old version's disk read. Flushes run on a background thread, and a lock makes the memtable swap and WAL switch happen together.
- **Recovery (`StateLoader`, `LSM`):** replays every WAL file in full, including production's existing old-format `wal`, with timestamp checks. It then writes the result to a segment and deletes the replayed WAL files. It also loads whatever index files actually exist, never reuses a segment number, and removes segment files that have no index.
- **Merge (`MergeService`, `LSMService`):** keeps the newest timestamp per key and writes through one buffered stream. The swap is coordinated with flushes so segment numbers stay in the right order after a restart.
- **File writes (`FileIOService`, `SegmentService`):** config, index and segment files are written to a temp file and renamed. New segment numbers are handed out by a synchronized method.

## Evidence (prodproxy replays)
| Run | Stale / missing during load | Final check of all acknowledged keys | p50 / p95 / max (ms) | Data on disk |
|---|---|---|---|---|
| before, 1× rate | 385 / 1156 | **2086 stale, 5126 missing** of 15,443 | 1 / 2 / 117 | 24 MB WAL + 2.6 MB segments |
| after, 1× rate | 0 / 0 | **0 / 0** of 15,433 | 1 / 2 / 108 | 2 MB WAL (current file only) + 6.1 MB segments |
| after, 4× rate | 0 / 0 | 0 / 0 of 19,937 | 1 / 1 / 53 | |
| after, 2× rate, merge threshold lowered to 2 | 0 / 0 | 0 / 0 of 18,967 | 1 / 1 / 93 | 2 merges ran; merged files deleted |

- **Recovery:** the server log shows each restart recovering its WAL. For example, one restart replayed 11,457 records from a single WAL file, and no reads were wrong afterwards.
- **Merge:** the normal threshold of 10 segments was never reached in a 5-minute run, so I set it to 2 for one run to exercise the merge, then put it back to 10 and rebuilt.
- **Remaining errors:** the connection errors (about 1.5% of requests) are clients hitting the server while it restarts. The count was about the same before the fix (420) and after (458).

## Not tested and other notes
- **Production's old 69 MB WAL:** every replica run started from an empty data directory, so recovery from an old-format WAL was never run. The code reads that file in full on first start, then deletes it. I wrote a local script to test it (`build/check/run.sh`), but running it needed approval, so it never ran. I couldn't delete it either, so it's still there for you to run or remove.
- **Payloads over 1000 bytes** now get a 500 instead of a false 200.
- **Writes are still not fsynced**, the same as before. They survive a process being killed, but not a power loss or kernel crash.

Nothing is committed.
