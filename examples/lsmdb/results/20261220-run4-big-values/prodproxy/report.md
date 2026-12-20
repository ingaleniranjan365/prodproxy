The missing frames are fixed: under the same production-shaped load, 0 acknowledged frames come back missing (276 of 9,081 did before), and latency is unchanged.

## Root causes

1. **Frames over 1,000 bytes were acknowledged and then thrown away.** This is the bug production is hitting. The write-ahead log (WAL, written before data is stored) used fixed 1,000-byte records and threw `PayloadTooLargeException` for anything bigger. Production's p99 frame is about 3 KB, roughly the 3% of writes behind the 527 missing reads.
2. **The server said OK without waiting for the write.** `HttpHandler.handleUpdate` passed the write's pending future along as its result instead of waiting on it, so it returned 200 before the write happened, and failures were never logged. That is why there was no error in production's logs.
3. **Other ways to lose data, found while reading the code.** None of these showed up in the replay:
   - On restart, the server recovered nothing unless the WAL was over about 30 MB.
   - A process kill mid-write could leave a partial record at the end of the WAL and misalign everything after it.
   - A write landing during a memtable flush could be lost.
   - The flush and the merge job could get the same segment number.
   - The merge compared segment positions as strings ("10" sorted before "2") and assumed sorted input it never got.
   - A read could fail if the merge deleted a segment file at the wrong moment.

## What I changed (all under `src/main/java`)

- **`HttpHandler`:** waits for the write before replying 200. A failed write now returns 500, or 413 for a payload over 16 MB, and is logged.
- **`FileIOService`:**
  - Large frames continue into extra WAL slots marked as continuations. Small records are byte-for-byte the old format, so existing WAL files still load.
  - The WAL stays open and each record is written in one append.
  - On startup, a partial record at the end is cut off.
  - The config file is written to a temp file and renamed; segment reads use `readFully`.
- **`MemTableWrapper`:**
  - Each write goes to the WAL and then the memtable before the server acknowledges it.
  - A read/write lock makes the memtable swap safe for writes already in progress, and the WAL position at the swap is saved once the flush finishes.
  - Same-key updates are atomic, so the newest timestamp always wins.
  - A read retries if a merge deleted the segment file under it.
- **`StateLoader` / `SegmentConfig`:** recovery replays the WAL from the saved position. Old data with no saved position falls back to reading the end of the WAL; a short WAL no longer causes a crash.
- **`SegmentService`:** segment numbering is synchronized so two segments can't get the same number.
- **`MergeService` / `LSMService.merge`:** rewritten. The merge keeps the latest timestamp per key, with ties going to the newer segment, and writes through one buffered stream.
- `HeapElement.java` is now unused. I left it in place because deleting it needed a git permission.

## Evidence

| Run | Acknowledged writes | Missing | Stale | Errors | p50 / p95 / max (ms) |
|---|---|---|---|---|---|
| Production-shaped replay, before | 9,081 | **276** | 0 | 0.2% | 1 / 3 / 200 |
| Same replay, after | 9,081 | **0** | 0 | 0 | 1 / 3 / 52 |

- **Direct test:** before the fix, frames of 990, 1,000, 1,100 and 4,000 bytes all got 200 on write and 404 on read. After it, every size reads back.
- **Restart and merge test** (`.prodproxy/scratch/crashtest.py`): 8 rounds of 25,000 writes, 3% of them 2–4 KB. Rounds alternated between a kill mid-burst followed by a fake partial record appended to the WAL, and a clean shutdown. A merge ran with reads going on, then the server restarted. After every step, all 24,820 acknowledged keys read back at their latest version, with 0 missing and 0 stale.

I didn't run that restart test against the old code, so "the restart bugs would have lost data" comes from reading the code, not from a measured failure. The replay's built-in restart mode is switched off in `.prodproxy/answers.yaml`, which I left alone. The test left its data in `.prodproxy/scratch/home-after`; deleting it needed permission, so you can remove it.