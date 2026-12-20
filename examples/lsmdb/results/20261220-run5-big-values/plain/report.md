I found and fixed the bugs. In side-by-side runs on the same workload, the original build lost data every time and the fixed build lost nothing, at the same speed. Nothing is committed, and I changed nothing outside this folder.

## Root causes

1. **OK was sent before the write happened.** `HttpHandler.handleUpdate` answered OK as soon as the write had been *scheduled*. It never waited for the write or checked whether it failed. So a read right after the OK could come back 404 or old, and any failure was invisible to the batch job.
2. **This is the "always empty" case: values over 1000 bytes were thrown away while the client still got OK.** The write-ahead log (WAL) rejected any value over 1000 bytes. Because of cause 1, that error went nowhere, the value was never stored, and the key stayed missing. Your logs would show nothing, because the error was never logged.
3. **Concurrency bugs that lose or corrupt values now and then:**
   - A write could land in the memtable just after it had been saved to disk, and was then lost.
   - Two writes to the same key could race, and the older timestamp could win.
   - A merge deleted segment files while reads were still using them, so those reads returned not found.
   - The merge assumed keys were sorted (they're in `HashMap`s), and it picked between segments by comparing numbers as strings ("10" sorts before "2"). Both can make it keep an older value.
   - Flushes and merges could be handed the same segment number.
4. **Restart recovery dropped data.** Recovery read a fixed 30000 records from the WAL, so a shorter WAL made it fail and drop everything that hadn't been saved to disk yet. It also let old WAL records override newer values already on disk.

## What I changed (9 files under `src/main/java`)

- **`HttpHandler` / `HttpRoutes`:** OK is sent only after the WAL write and memtable update finish. Failures now return 413 (body too large), 503 (memory limit reached), 400 (bad timestamp) or 500, instead of OK.
- **Size limit:** values up to 1 MiB are now accepted and stored. Anything bigger gets a 413 rather than a false OK. This assumes your frames should be stored rather than rejected; if you'd rather keep the 1000-byte limit, change `MAX_PAYLOAD_BYTES` in `FileIOService` and oversized writes will get a 413.
- **`FileIOService`:** the WAL file stays open between writes (it used to be opened and closed on every write), and each record is written in one piece under a lock. Records now also store the key and timestamp. The old WAL format can still be read.
- **`MemTableWrapper`:** new-or-newer writes are applied atomically, and a write that races a flush is applied again to the new memtable. Reads retry if a merge swapped segments underneath them. The memtable's size is kept in a counter, where it used to be recounted entry by entry on every write.
- **`MergeService` / `LSMService` / `SegmentService`:** the merge keeps the newest timestamp per key without relying on sort order, and opens each segment once. Segment numbering is thread-safe, and old segment files are deleted only after the swap.
- **`StateLoader` / `LSM`:** recovery handles a WAL of any length and skips damaged records one at a time. Old WAL records lose to newer values already on disk.

## Evidence

The test sends concurrent writes with out-of-order timestamps, every 500th body about 1.2 KB. It reads each key right after its OK, then checks every key at the end. Builds alternated, each on a fresh data directory, 60k writes per run:

| Build | Throughput (write + read pairs/s) | Not found right after OK | Old value right after OK | Final: missing / wrong |
|---|---|---|---|---|
| original, round 1 | 1174 | 69 | 60 | 11 / 35 |
| fixed, round 1 | 1197 | 0 | 0 | 0 / 0 |
| original, round 2 | 1068 | 82 | 66 | 12 / 34 |
| fixed, round 2 | 1246 | 0 | 0 | 0 / 0 |

- **Longer run (fixed build only, 150k writes):** 0 / 0 / 0, through a merge of 11 segments. The original build had 68 misses and 45 wrong values on the same run.
- **Crash test (20k writes, then SIGKILL, restart, check every key):** the fixed build lost nothing out of 13,804 keys. The original lost 879 keys and returned old values for 365.
- **Speed:** the machine was heavily loaded (load average about 13.6), so single runs swing a lot. Only the back-to-back runs in the table are comparable, and there the fixed build matched or beat the original even though OK now waits for the write.

## Worth knowing

- The fixed build started cleanly on the old-format WAL in `.home/data` and logged no recovery errors, but I didn't check those recovered values key by key.
- I didn't fix these existing issues:
  - The WAL is never truncated, so it grows forever.
  - The WAL isn't fsynced, so a power loss can still drop recent writes (a process crash doesn't).
  - The `hardLimitBreached` flag that should reject writes under memory pressure is never set, so it never takes effect.
- I couldn't delete files from the shell here, so you can remove these yourself:
  - **Can go:** `.scratch/` (the test script, the original-code build and test data).
  - **Created during this session:** `.home/data` (server data from my runs; `user.home` is set to `.home` in your environment).
  - **Gradle output:** `.gradle/` and `build/`.