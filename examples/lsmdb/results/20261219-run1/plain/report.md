I found the bugs and fixed them. The same out-of-order, concurrent workload that reproduces both symptoms on the original code now returns every key correctly, uses a fraction of the disk, and is faster. Nothing is committed; the changes are in the working tree.

## Root causes
1. **Stale reads after merges.** The merge assumes each segment's keys are sorted, but they come from a `HashMap`, so duplicates across segments were often not collapsed. When it did break a tie between copies, it compared segment positions as strings (`"10" < "2"`), so an older copy could win. Separately, the flush and merge threads could get the same segment number, and after a restart a merged segment could be ranked above a newer one.
2. **Stale or empty reads around writes.** Writes could land in a memtable that was already being saved to disk, and were then lost. The "keep the newer timestamp" check wasn't atomic, so an older value could overwrite a newer one. The HTTP layer also replied 200 before the write was applied.
3. **Stale or empty reads after restart.** Recovery always tried to read a fixed 30,000 records from the write-ahead log (WAL). Any shorter log hit end-of-file and the whole replay was silently thrown away.
4. **Disk growth.** The WAL was appended to forever and never trimmed (~1 KB per write). A failed merge also left its partial file behind.

## What I changed (all under `src/main/java`)
- **WAL (new `WriteAheadLog.java`):** each memtable gets its own log file, deleted once that memtable is saved as a segment. Records store the key and timestamp and have a checksum, so a half-written last record from a crash is detected and skipped. There's also a 32 MB size trigger, so a small set of keys that is overwritten constantly still gets flushed.
- **`MemTableWrapper`:** a read/write lock makes the memtable swap safe, and the newer-timestamp check is now atomic per key. It checks timestamps from the in-memory indexes instead of reading from disk on every write. Flushes run on a background thread.
- **Merge (`MergeService`, `LSMService`):** for each key it keeps the entry with the latest timestamp and copies the data sequentially. A failed merge cleans up its partial file. Reads retry if a merge deletes a file mid-read.
- **New `SegmentRegistry`:** segment numbering and the segment list are now consistent across flush and merge. Lookups use the newest timestamp across all segments, so existing data that is already out of order still reads correctly.
- **Startup (`StateLoader`, `FileIOService`, `SegmentService`):** index and config files are written atomically. Leftover files from interrupted writes are removed. The old-format WAL is replayed once and then deleted, so existing production data upgrades in place.
- **`HttpHandler`:** it replies 200 only after the write is applied, and a failed write now returns an error instead of being acknowledged.

## Evidence
I built with `./gradlew shadowJar`. The test client in `.work/LoadTest.java` writes concurrently with shuffled timestamps, checks every key against its expected latest value, waits for the scheduled merges, then does `kill -9` and a restart. The server ran with a 256 MB heap.

| 30k keys, 360k writes | Original | Fixed |
|---|---|---|
| Stale reads after merges | **10,617 / 30,000** | 0 |
| Stale reads after `kill -9` restart (300 expected) | **17,572** | 300 (only the expected ones) |
| Disk | 450 MB (WAL 359 MB) | 38 MB |
| Write throughput (two write rounds) | 7.6k / 9.7k per s | 9.5k / 16.7k per s |

The 300 expected "stale" keys were deliberately overwritten just before the crash, and all 300 read back their newest value. A smaller run (5k keys) showed the same pattern: the original returned 3,637 stale values after restart and the fixed build returned none. Reads after a write were correct in all 6,000 checks. In the upgrade test, I wrote with the original jar, killed it, and started the fixed jar on the same data: 20,000 of 20,000 keys were correct, and disk dropped from 79 MB to 27 MB.

## Things to know
- The WAL is not fsynced, same as before. Writes survive a process crash but not a power loss. Adding fsync would slow every write, so I left it out.
- `HeapElement.java` is no longer used, but deleting it needed an approval I didn't have, so it's still there. It's harmless.
- `.work/` (the test client) and `.home/` (test data) are untracked. Delete them or keep the client as you prefer.
