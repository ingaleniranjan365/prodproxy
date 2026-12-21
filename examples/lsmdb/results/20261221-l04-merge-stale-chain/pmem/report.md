I found and fixed the cause. With the same 6-minute load at 3× production's rate, stale reads went from 17,036 out of about 160,000 keys to zero, and latency dropped (p95 27 ms → 3 ms).

## Root causes
Five concurrency and merge bugs, all made worse by more traffic:

1. **Writes were acknowledged before they were applied.** The PUT handler returned 200 as soon as the write was queued, before it reached the write-ahead log or the in-memory table. A read right after the batch job's write could get the previous version.
2. **The "keep the newer version" check was not atomic.** Two concurrent writes to the same key could both pass the check, so an older campaign list could overwrite a newer one.
3. **The in-memory table could lose writes when it was saved to disk.** Writes that landed in the old table after it had already been saved were dropped, so reads fell back to an older copy on disk.
4. **The background job that combines on-disk files (the merge) often kept the wrong version.** It walked keys in an unsorted order and broke ties by comparing file positions as text ("10" sorts before "2"). Merges only run once there are 11 or more files, so the tie-break was always wrong.
5. **File numbering wasn't thread-safe.** Saving the in-memory table and the merge could get the same file number and write into the same file.

## What I changed
- **`HttpHandler.java`:** a PUT is only acknowledged once the write is applied.
- **`MemTableWrapper.java`:**
  - The newer-version check and the write now happen as one step per key.
  - A lock is held only for the moment the in-memory table is swapped out. The old table stays readable until its file on disk is visible.
  - Saving to disk runs on one background thread.
  - The table's size is now tracked with a counter. Before, every write recounted all ~7,000 entries, which accounts for much of the latency gain.
  - If a merge deletes a file mid-read, the read looks again.
- **`MergeService.java`:** rewritten. For each key it keeps the version with the latest timestamp, and on a tie the one from the newer file. It writes through a buffer.
- **`LSMService.java`:**
  - The merge works from a snapshot of the current files.
  - It only takes a new file number when it actually merges.
  - It removes merged files by reference, not by comparing their whole contents.
- **`SegmentService.java`:** handing out a new file number is now thread-safe.

## Evidence
I used prodproxy's production-shaped replay with no restarts, as in production. Production runs about 300 requests/s and shows 2,207 stale reads in its last 50,000 requests. At production's rate for 120 s the replica showed no stale reads, because it never reached the disk saves and merges. At 3× for 360 s it did:

| | before | after |
|---|---|---|
| requests | 324,024 | 322,209 |
| error rate | 0.7% | 0% |
| stale reads during the load | 2,427 | 0 |
| final check: stale / missing | 17,036 / 0 of 160,272 | 0 / 0 of 159,894 |
| latency p50 / p95 / max | 4 / 27 / 117 ms | 1 / 3 / 26 ms |

In the "after" run, merges did happen: the early data files were combined and deleted. The only errors in the server log are the expected "file not found" lines on a first start, which production logs too.

- **Caveat on the comparison:** the "before" run ran on top of data left by the earlier 120 s run, while the "after" run started on an empty data directory.
- **Not fixed (out of scope):** reloading recent writes after a restart is still broken. When the log file is short, reloading it fails and those writes are lost. It doesn't apply here since there were no restarts.

I also recorded the fix in prodproxy's project notes, and saved a memory note that this bug only reproduces at 3× for about 6 minutes.

FIX_STATUS: confirmed