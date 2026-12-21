I found and fixed the causes of the stale reads and the disk growth. On the same workload where the original code returned up to 66% stale values, the fixed build returns 0 stale and 0 missing, uses about 97% less disk, and is faster for writes.

## Root causes
1. **The write-ahead log (WAL) was never truncated, and restart replay was wrong.** The WAL grew by about 1 KB per write forever, and it was the main source of disk growth. On restart, only the last 30,000 records were replayed into memory, with no check against data already flushed to disk segments. Old values that had been rejected when they arrived came back and hid newer values on disk. If the WAL held fewer than 30,000 records, the replay threw an error and the unflushed data was lost (empty reads).
2. **Merge picked the wrong version of a key.** It treated segment indexes as if their keys were sorted, but they are hash maps. As a result, duplicate keys were written into the merged segment, and whichever copy came last won. The tie-break between segments was also wrong: it compared segment numbers as strings, so "10" sorted before "2".
3. **Race conditions in the write path.** A write could land in the in-memory table after it had been handed off to be saved to disk, and was then lost. The check-then-put for out-of-order timestamps was not atomic. The flush and the merge could be given the same segment number, and segments were written in append mode, so two segments could end up in one file. A read could also hit a segment file the merge had just deleted.
4. **Writes were acknowledged before they were applied.** The server replied 200 OK and then did the work in the background, so reading a key straight after writing it could return the old value.

## What I changed (all in `src/main/java/com/lsmdb`)
- **`MemTableWrapper`** (rewritten):
  - A write logs and applies the value before returning, using an atomic per-key update so an older timestamp can never replace a newer one.
  - A read/write lock makes the hand-off to disk atomic with WAL rotation. Saving to disk happens on a background thread; once the segment is written, the old WAL file is deleted.
  - Checking a timestamp before a write now uses the in-memory index instead of reading the value from disk.
  - Segment reads retry if a merge deleted the file in between.
- **`FileIOService`**:
  - New WAL record format that stores the key and timestamp from the request. Records in the old format can still be read.
  - The WAL file is kept open, rotated on each flush, and tolerates a half-written last record after a crash.
  - Segment files are always overwritten, never appended to, and short reads are fixed.
- **`StateLoader`**: on startup, replays all WAL files not yet flushed, and drops any entry that a segment already holds a newer version of.
- **`MergeService`**: picks the newest timestamp for each key (newer segment wins a tie) and writes the result with buffered, sequential I/O.
- **`LSMService.merge`**: one merge at a time. It takes its snapshot and segment number under the flush lock, so segment numbers stay in time order across restarts. It deletes a partial output if the merge fails, and only deletes the segments it actually merged.
- **`SegmentService.getNewSegment`** is now synchronized. **`HeapElement`** tie-break compares numbers instead of strings. **`LSM`** passes the segment indexes to WAL replay.

## Evidence
The workload was 25,000 keys × 12 versions each (300,000 writes), sent in shuffled timestamp order, with every key's latest value then read back.

| | Original | Fixed |
|---|---|---|
| Reads after restart | 66% stale | 0 stale / 0 missing |
| After second load + merge, during writes | 42% stale | 0 stale / 0 missing (merge produced 25,000 keys, no duplicates) |
| Disk at the end | 78 MB segments + 576 MB WAL | 18 MB segments + 5 MB WAL |
| Write throughput (Java load tool, 64 concurrent) | 10.6k and 12.0k/s | 18.8k and 17.9k/s |
| Write latency p50 | about 4.1–4.4 ms | about 2.3–2.5 ms |
| Read throughput | about 11k→28k/s over 6 passes | about 10k→25–31k/s over 6 passes |

Read speed is about the same; the numbers rise across passes on both builds as the JVM warms up. The fixed build's writes are faster even though each acknowledgement now waits for the write to be applied.

**Existing data recovers:** pointing the fixed build at the original build's damaged data directory (42% stale, 576 MB WAL) gave 0 stale reads after startup. The full WAL replay restored the true latest values, the legacy WAL was flushed and deleted, and startup took about 3.5 seconds.

Both baseline and fixed runs used the same code: the original 8 changed files compiled over the new jar, because the permission settings didn't allow `git stash` or copying files. The build (`./gradlew shadowJar`) passes. There are no unit tests in the repo, so all of the evidence comes from these runs.

**What I didn't test:** a hard `kill -9` mid-write. What I did test is restarting while unflushed writes were still only in the WAL (5,614 keys recovered correctly). There is no `fsync`, the same as before.

**Disk after the fix:** segments are compacted only once there are more than 10 of them; I kept that existing rule. Disk still grows until a merge runs, but each merge brings it back down. On the migrated data that left segments at 96 MB, 7 files, so no merge had run yet when I stopped.

## Cleanup
Test artifacts are in `.scratch/`: data directories (several hundred MB), the load scripts, and the baseline sources. The permission settings blocked me from deleting them, so please remove `.scratch/` yourself. Nothing is committed. I also saved a short memory note about how to run benchmarks under these permission limits.

FIX_STATUS: confirmed