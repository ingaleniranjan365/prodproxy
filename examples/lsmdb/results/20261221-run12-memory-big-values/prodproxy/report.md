The missing frames were every write with a body over 1000 bytes. The server answered `200 OK` and then threw the write away. That's fixed: the "after" run with production-shaped load has 0 missing reads, down from 276 of 9081 before, with the same latency.

**Root causes**
- **Main cause:** the write-ahead log (WAL) stored each record in a fixed 1000-byte slot and refused anything bigger. That refusal happened in a background step nobody waited for. `HttpHandler.handleUpdate` sent `200 OK` before the write had happened, so the client got an OK, the write was dropped, and nothing logged an error. Production's payload p99 is 3095 B, so about 3% of frames hit this, and those frames are always missing.
- **Other bugs that can lose or hide frames:**
  - Writes that arrive while the in-memory table is being saved to a segment file could be lost.
  - The background save and the background merge could both get the same segment number.
  - The merge assumed its input keys were sorted, and they weren't. It also compared segment numbers as text ("10" sorts before "2"), so an older version could win.
  - A read could open a segment file just after the merge deleted it, and return 404.
  - After a restart, if the WAL held fewer than 30,000 records, recovery failed and every write not yet saved to a segment was lost.

**What I changed** (all under `src/main/java`)
- **`FileIOService`:** new WAL file `wal.v2` with no size limit. Each record stores its own length, id and timestamp. Appends go through one shared file handle, which is cheaper than reopening the file for each write. On startup the newest records are read back from the end of the file, and a half-written last record is cut off. An existing old-format `wal` is converted once, then deleted. Segment files are now written from the start instead of appended to.
- **`MemTableWrapper`:** the future it returns now completes only after the WAL append and the in-memory insert. A failure now fails the write instead of being ignored. Saving to a segment happens afterwards and doesn't delay the response. Swapping in a fresh in-memory table is now locked against writes in progress. "Newest timestamp wins" is now a single atomic step. The timestamp check reads only the index, not the payload from disk. A segment read retries if a merge removed the file.
- **`HttpHandler` / `HttpRoutes`:** OK is sent only after the write has completed, otherwise an error comes back (500 instead of an invalid status code).
- **`SegmentService`:** segment numbers are handed out one at a time (`synchronized`).
- **`LSMService` / `HeapElement`:** the merge sorts keys, compares segment numbers as numbers, and skips empty segments.
- **`StateLoader` / `LSM`:** recovery uses the new WAL and skips a record if a segment already holds a newer version. If the WAL can't be read at all, the server now refuses to start instead of silently starting empty.

**Evidence**
- **Direct check:** before the fix, payloads of 990, 1500 and 3900 bytes got `200` on write and `404` on an immediate read. After it, all return `200` with the full body.

| Run (120 s, 1× production rate) | Missing | Stale | Errors | p50 / p95 / max |
|---|---|---|---|---|
| Before | 276 of 9081 (+30 during the run) | 0 | 0.2% | 1 / 2 / 95 ms |
| After | 0 of 9081 | 0 | 0 | 1 / 2 / 66 ms |

- **10× production rate for 150 s:** 150,010 requests, 0 missing, 0 stale, p95 2 ms.
- **Stress run** (90k keys, 124.5k writes, 5% big frames, some deliberately older-timestamp writes, SIGKILL halfway): 0 missing and 0 stale after the writes, again after a merge of 24 segments into 1, and again after a SIGTERM restart. The server log shows no errors after the fix.

**Limits**
- The standard load never triggers a merge or a restart, so those paths were only exercised by my stress run.
- I couldn't run that stress run against the original code: my `git stash` was declined.
- The old-WAL conversion is only reasoned through: every test started from empty data.
- A small window remains where a merge and a segment save overlapping could give a stale (not missing) read after a restart.
- prodproxy's memory is turned off here, so `record_fix` didn't store anything.
- My probe and stress scripts are in `.prodproxy/probe/`.

FIX_STATUS: confirmed