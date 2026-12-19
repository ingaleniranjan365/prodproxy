I fixed the stale reads, the 404s and the disk growth. Under the same production-shaped load, with a rolling deploy and an OOM kill in the middle, the server now returns every acknowledged key with its latest value, and latency is unchanged.

## Root causes
1. **Writes were lost on every restart (the 404s).** On startup the server read a fixed 30 MB from the end of the WAL. When the WAL was smaller, or its last record was half-written by a kill, the read failed (the `java.io.EOFException` in production's log) and the server started with an empty memtable. Every write that hadn't yet gone to a segment was gone.
2. **Merges and the memtable swap returned old values (the stale reads).**
   - The merge assumed each segment's keys were sorted, but they come from a `HashMap`.
   - When the same key was in several segments, the merge chose between them by comparing segment positions as strings ("10" sorts before "2"). Merges only run with more than 10 segments, so it kept an older copy.
   - Writes landing during the memtable swap could go into the table already being saved and be dropped.
   - After a restart, the WAL replay could put an older value in front of a newer one already in a segment.
3. **Writes were acknowledged too early.** A PUT got its 200 before the write reached the WAL or the memtable.
4. **The disk kept growing.** The WAL was never cut back: every write took 1,004 bytes forever (72 MB of the 104 MB in production). Crashes also left half-written segment files behind.

## What I changed
All under `src/main/java`:
- **New `WriteAheadLog.java`:** one WAL file per memtable, deleted once that memtable is saved as a segment. Each record carries the request's timestamp and a checksum, so a half-written last record is detected and skipped.
- **`StateLoader` (startup):**
  - finds segments by listing the directory, newest first;
  - removes leftovers from crashed writes;
  - replays every WAL, including the old single `wal` file from before this change, keeping only values not older than what's on disk;
  - saves the result as a segment before serving, then deletes the replayed WALs.
- **`MemTableWrapper`:**
  - each write goes to the WAL and the memtable before it returns;
  - writes to the same key are handled one at a time;
  - the memtable swap and WAL switch happen together;
  - the memtable being saved stays readable until its segment is visible;
  - a flush that fails is retried.
- **`MergeService` / `LSMService.merge`:** the merge keeps the copy with the newest timestamp and writes to temp files that are renamed into place. A lock shared with flushes makes sure segment numbers (which set the order after a restart) are always right.
- **`HttpHandler`:** replies 200 only after the write has completed.
- **`FileIOService` / `SegmentService`:** segments, indices and config are written via temp file and rename; segment numbers are handed out one at a time.

## Evidence
Replica runs at production's rate (a 3× run follows the table):

| | before | after |
|---|---|---|
| Missing at final check | 6,573 of 8,875 keys | 0 of 8,862 |
| Stale at final check | 136 | 0 |
| Missing / stale during the run | 589 / 7 | 0 / 0 |
| Latency p50 / p95 / max | 1 / 2 / 123 ms | 1 / 2 / 91 ms |

- **Higher load:** at 3× production's rate for 3 minutes, still 0 stale and 0 missing out of 18,587 keys, p50 1 ms and p95 2 ms.
- **Restarts:** the log shows each restart recovering from the WAL, for example "Replayed 2855 records … Recovered 2762 keys" after the SIGKILL. Startup takes about 0.25 s.
- **Disk:** after about 36,000 writes the data directory is 12 MB, with only the current WAL (2.4 MB) left. The old WAL alone would have been about 36 MB and growing.
- **Stress test** (`src/test/java/com/lsmdb/LSMDurabilityTest.java`), which passes:
  - 64,000 writes from 16 threads, arriving out of order, while merges run, checking each write can be read back;
  - a simulated kill that leaves a half-written WAL record and crash leftovers, then two restarts, checking every key has its newest value;
  - an old-format WAL from a pre-fix data directory, migrated correctly.

  It's a plain `main` program rather than JUnit, because Gradle couldn't download JUnit from here (no network access). Run it with `java -cp build/libs/com.lsmdb-vertx-fat.jar:build/classes/java/test com.lsmdb.LSMDurabilityTest` after `./gradlew shadowJar compileTestJava`.

The connection errors (392 before, 418 after) are requests sent while the process was down for the deploy and the kill; changing the code doesn't remove that downtime. I didn't touch `.prodproxy/answers.yaml`, and nothing is committed. The builds created `build/` and `.gradle/` in the folder.
