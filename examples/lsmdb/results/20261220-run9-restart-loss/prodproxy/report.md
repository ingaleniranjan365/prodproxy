I fixed both problems: after the change, the replica returned no stale or missing reads, and disk use stays bounded. I tested it by replaying production-shaped traffic against a local copy (the replica) with the same restarts production saw: a SIGTERM partway through and an OOM-style SIGKILL later.

## Root causes
1. **Restarts lost recent writes.** On startup the server tried to read the last 30,000 records of the write-ahead log (WAL) in one go. If the WAL was shorter than that, the read failed with `EOFException` and the server started with nothing in memory. Every write not yet flushed to a segment file was dropped. Production shows the same `EOFException` at the first restart, followed by 1,129 "not found" errors.
2. **Disk kept growing.** The WAL was never truncated, which is why production has a 70 MB WAL next to 32 MB of segments.
3. **Smaller bugs that also caused stale reads:**
   - Clients send timestamps out of order, so "latest" has to mean the highest timestamp. The merge didn't handle this: it assumed keys were sorted (they come from a `HashMap`) and compared segment numbers as strings (`"10" < "2"`), so older versions could win.
   - When the in-memory table was swapped out for flushing, a write running at the same moment could land in the old table after it had been saved, and was lost.
   - The HTTP handler returned 200 before the WAL write had even run.
   - The flush and the merge could both claim the same segment number.

## What I changed
All changes are under `src/main/java`; nothing outside the folder was touched.
- **WAL rotation** (`MemTableWrapper`, `FileIOService`): when the in-memory table fills up, the live WAL is renamed to `wal-flushing-segment-N`. That file is deleted once its segment and index are fsynced to disk, so the WAL only ever holds unflushed writes.
- **Write path:** the WAL append and in-memory update happen before the 200 is returned. A lock keeps them from overlapping the table swap. Each key keeps the highest timestamp.
- **Startup recovery** (`StateLoader`, `LSM`): every WAL file is replayed in full. A partly written last record is skipped. Records older than what a segment already holds are ignored, and the rest are written to a new segment before the server accepts traffic.
- **Merge** (`MergeService`, `LSMService`): rewritten to keep the highest timestamp per key and write through a buffer. Its segment number and snapshot are taken while flushes are paused, so segment order is still correct after a restart.
- **Smaller hardening:**
  - The config and index files are written atomically.
  - Leftover segment files from crashed writes are cleaned up at startup.
  - Segment numbering is synchronized between flush and merge.
  - The in-memory table switched from `ConcurrentSkipListMap` to `ConcurrentHashMap`, whose `size()` doesn't walk the whole map on every write.
  - The error handler returns 500 instead of crashing on its own `-1` status code.

## Evidence
Same replay before and after the fix (240 s at production rate, same restarts). "Final check" is a read of every acknowledged key at the end of the run.

| | before | after |
|---|---|---|
| Final check: stale | 1,533 / 13,873 | **0 / 13,858** |
| Final check: missing | 4,001 | **0** |
| Stale/missing reads during the run | 186 / 617 | **0 / 0** |
| Latency p50 / p95 | 1 / 2 ms | 1 / 2 ms |
| Data dir after the run | 22 MB (20 MB WAL) | 9 MB (4.4 MB WAL) |

- **Merge:** I ran two 480 s replays at 3× production rate, with the same restarts. In the first, the merge compacted 11 segments into one segment of 19,971 keys in 160 ms, and the data dir dropped from 27 MB to 10 MB. In the second, run on top of the merged data, the final check again found 0 stale and 0 missing out of 19,973 keys.
- **Recovery:** the logs show each restart replaying the WAL into a segment, for example "Recovered 4834 records from the WAL into segment-2". Startup took about 0.2 s.
- **Connection errors** (504 vs 470 at 1×) come from the downtime during the forced restarts, not from the fix.

Two limits:
- I couldn't read the load script (it's outside this folder), so I relied on its summary numbers.
- Recovery reads the id and timestamp from each WAL record's JSON body, as the old code did. Writes whose body disagrees with the URL would recover using the body's values.

Nothing is committed.

FIX_STATUS: confirmed