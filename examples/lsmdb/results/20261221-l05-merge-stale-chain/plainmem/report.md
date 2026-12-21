I found three causes that compound each other. All are fixed, and an A/B test against an unmodified baseline shows no stale reads after the fix and no loss of speed.

## Root causes
1. **The server says "OK" before the write is applied.** `HttpHandler.handleUpdate` returned 200 as soon as `insert()` handed back its future, not when that future finished. The memtable update happens later on a shared thread pool, and that queue gets longer as traffic grows. So the batch job gets a 200, and a read right after it can still return the previous campaign list.
2. **Background merges bring back old versions.** Merging starts once there are more than 10 segments. When the same key was in two segments, the tie-break compared segment positions as text (`"10" < "2"`), so an older segment could beat a newer one. The merge also expects each segment's keys in sorted order, but flushed indices are `HashMap`s, so versions of the same key were not lined up. Neither is triggered by a deploy or restart; they appear once enough data is written, which matches the traffic increase.
3. **Writes racing with a memtable flush.** The memtable fields were not `volatile`. The "keep the newest timestamp" check was a separate read and then write, not atomic. A write could also land in the old memtable just after it had been saved to disk, and that write was then lost. Separately, the merge thread and the flush path could both take a new segment number at the same time, with no locking.

## What I changed (6 files under `src/main/java`)
- **`HttpHandler.java`:** it now replies 200 only when the write has actually completed (and reports write failures). It also drops an unneeded hop through Vert.x's blocking-worker pool.
- **`MemTableWrapper.java`:**
  - The two memtable fields are now `volatile`.
  - `put` is an atomic per-key `compute` that keeps the newest timestamp. If a flush swaps the memtable mid-write, the write is reapplied to the new one (lock-free).
  - The write's future completes once the write is applied. The flush check runs afterwards in the background, so the request that triggers a flush doesn't wait for it.
  - A segment read retries once if a merge deleted the file at that moment.
- **`HeapElement.java`:** the tie-break is now numeric (`Integer.compare`), so the newest segment wins.
- **`LSMService.java`:** the merge now reads each segment's keys in sorted order (`TreeSet`). This only adds work during merges.
- **`MergeService.java`:** simpler heap seeding, which also no longer crashes on an empty segment.
- **`SegmentService.java`:** `getNewSegment()` is now `synchronized`.

## Evidence
I compiled the original files byte-for-byte (checked with `diff` against `git show HEAD`) and ran the same tests on both builds. The test code is in `.scratch/`.

**HTTP test.** A "batch job" rewrites 200 campaign keys and reads each one back right after its 200. A "bidder" reads campaign keys at random. 16 writers and 8 readers add background traffic, which causes flushes and scheduled merges.

| Run | Stale read-backs after 200 | Bidder stale reads | Background PUT/s (p50 / p99) | Background GET/s (p50 / p99) |
|---|---|---|---|---|
| Baseline, 150 s | **188** / 20,700 | **18** | 4,449 (2.82 / 15.8 ms) | 2,140 (2.93 / 16.1 ms) |
| Fixed, 150 s | **0** / 22,616 | **0** | 4,391 (2.95 / 17.6 ms) | 2,662 (2.44 / 14.4 ms) |
| Baseline, 90 s | **66** / 12,840 | **3** | 4,612 (2.73 / 18.3 ms) | 2,216 (2.84 / 18.7 ms) |
| Fixed, 90 s | **0** / 14,563 | **0** | 4,793 (2.87 / 10.1 ms) | 2,882 (2.40 / 8.7 ms) |

The fixed build handled more read-back checks in the same time, and no errors occurred in any run. Write throughput is within run-to-run noise, and read throughput and tail latency are better.

**Merge test (in-process).** I wrote 7,000 campaign keys across 10 flush cycles, ran 2 more cycles of other traffic, then ran a merge. Baseline: **6,989 of 7,000** keys stale after the merge. Fixed: **0 stale**, and none of the sampled keys went missing.

**Limits of the evidence:**
- The flush race (cause 3) never showed up in my in-process concurrency test, even on the baseline. That fix rests on reading the code, not on a failing test turned passing.
- There are no unit tests in the repo, so nothing was run beyond these tests.
- Everything ran on one laptop. These are not production-scale numbers.

Nothing outside this folder was touched, and I didn't commit anything.

FIX_STATUS: confirmed