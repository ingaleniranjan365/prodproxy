I found and fixed four bugs behind the stale/empty reads and one behind the disk growth. Afterwards, every test read was correct, including after hard crashes and merges, and writes got a little faster.

## Root causes

1. **Disk growth: the write-ahead log was never trimmed.** Every write, including ones ignored for having an older timestamp, added a fixed 1,004-byte record to `~/data/wal`, and nothing ever removed old records. In my baseline run it was 192 MB of the 213 MB data dir.
2. **Restart brings back old values.** On startup the server reloaded the last 30,000 log records as current data without checking what the segments already held. Ignored older writes in that window were reloaded and hid the newer values stored on disk. If the log was shorter than 30 MB, the reload failed and everything not yet written to a segment was lost.
3. **PUT answered "OK" before the write was applied.** The write ran asynchronously after the response, so a read right after a PUT could miss it, and errors such as an oversized payload were ignored.
4. **Write races.** When the in-memory table was written to disk, writes still in flight went into the table being saved and could be lost. The "keep the newest timestamp" check and the update were also two separate steps, so an older value could win.
5. **Merge could keep the wrong value.** The merge assumed sorted keys but segment indexes are unordered, and on ties it compared segment numbers as text ("10" sorts before "2"). Two background jobs could also be given the same segment number. I found this one by reading the code; it didn't come up in my baseline run.

## What I changed
- **Log:** a new log file is started each time the in-memory table fills up, and the old one is deleted once its data is safely on disk. Records now store the key and timestamp from the URL. Older writes are rejected without being logged.
- **Startup:** replays all log files (including an existing old-format `wal`, which is then deleted) using the same newest-timestamp rule, writes the result to disk, and removes leftover unusable files.
- **Writes:** a lock stops the table from being saved while a write to it is in progress. The newest-timestamp check and update are now one atomic step. The save runs on a background thread, and the newest-timestamp check uses only the in-memory index instead of reading the old value from disk.
- **Reads:** across segments, the value with the latest timestamp wins. A read that races with a merge deleting a file retries.
- **Merge:** rewritten to pick the newest value per key and copy data sequentially. The new segment is synced to disk and swapped in before the old files are deleted. Segment numbering is now thread-safe, and index and config files are written in a way that can't leave them half-written.
- **HTTP:** a PUT is acknowledged only after the write is applied. Errors now return sensible status codes (oversized payload gets 413, a bad timestamp gets 400) instead of breaking the error handler.

The changes are in `LSM`, `StateLoader`, `MemTableWrapper`, `FileIOService`, `LSMService`, `MergeService`, `SegmentService` and `HttpRoutes`. Nothing outside the folder was touched.

## Evidence
I used a Python load test (`.lsmtest/loadtest.py`): 16 threads, keys written in random order with shuffled timestamps, a read-after-write check on 5% of writes, then a full readback against the expected newest values. The server ran with `-Xmx256m`.

| 200k writes / 20k keys | Original | Fixed |
|---|---|---|
| Write rate | 3,023/s | 3,622/s |
| Write latency p50 / p99 | 4.18 / 17.55 ms | 3.68 / 12.05 ms |
| Stale reads right after a PUT | 18 of 9,955 | 0 of 9,955 |
| Full readback | 20,000 correct | 20,000 correct |
| **Readback after a hard kill and restart** | **13,117 of 20,000 stale** | 20,000 correct |
| Disk used | 213 MB (log: 192 MB) | 22 MB |

- **Upgrading existing data:** I started the fixed build on the data the original left behind (13,117 stale after restart). It replayed the old log: all 20,000 keys read correctly, the old log was deleted, and disk went from 213 MB to 31 MB.
- **Merge:** a larger run (480k writes, 60k keys) had a merge happen mid-load (15 segments → 1 in about 1.1 s). There were 0 stale read-after-write checks out of 23,954, all 60,000 keys were correct, and still correct after a hard kill and restart. Write rate stayed at 3,530/s.
- **Not tested:** read speed was about the same before and after, but my Python client was the bottleneck, so this doesn't measure server-side read performance. I also didn't run the oversized-payload request (the bad-timestamp one returned 400), and there are no unit tests in the repo.

One behaviour change: on first start after upgrading, the server replays the whole old `wal` once before it starts serving. With a very large production log, that first start will take a while.

Test data and scripts are still in `.lsmtest/` and `.home/` inside the folder, which I couldn't delete without approval. You can remove them; nothing is committed.
