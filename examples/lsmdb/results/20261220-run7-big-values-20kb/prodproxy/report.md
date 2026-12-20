I found and fixed the missing frames. After the fix, no acknowledged frame comes back missing, in production-shaped replays or in my own restart and merge test, and latency is unchanged.

## Root causes

1. **Main cause: large frames were acknowledged but never stored.** The write-ahead log refused any payload over 1000 bytes. In production, payloads go up to 58 KB, and the largest 1% are 44 KB or more. The HTTP handler also sent OK before the write had run, so these rejections were never reported. The batch job got OK, and the frame was lost every time. That explains "a small number, always": the share of writes that are large.
2. **Other ways acknowledged writes could be lost:**
   - **Flush race:** a write could land in the in-memory table just after it was saved to disk, and then be dropped.
   - **Recovery after a restart:** if the log was shorter than 30,000 records, recovery hit an error and came back with an empty table. It also only replayed the newest 30,000 records, which could miss unsaved data.
   - **Flush and merge running together:** both could pick the same segment number and overwrite each other's files.
   - **Merge picking the wrong version:** it assumed keys were sorted (they aren't) and compared segment positions as text ("10" before "9"), so it could keep an older version of a key.
   - **Crash-unsafe files:** the segment state and index files were written in place, so a kill mid-write could leave them truncated.

## What I changed
All changes are under `src/main/java`:
- **`HttpHandler`:** replies OK only after the write is in the log and the in-memory table, and returns 500 if it fails.
- **`FileIOService`:**
  - Log records can now be any size. Small records keep the exact old layout, so existing log files still read correctly.
  - Log writes go through one locked append stream, which also saves opening and closing the file on every write.
  - Config and index files are written to a temp file and renamed into place.
  - A flush that can't write its segment or index now fails instead of only printing a stack trace.
- **`MemTableWrapper`:**
  - A read/write lock makes the switch to a fresh in-memory table atomic.
  - After each flush it saves the log position reached, in a new `wal.checkpoint` file. `segmentState.json` keeps its format.
  - An older write can no longer overwrite a newer one for the same key.
  - Segment reads retry if a merge deletes the file mid-read.
- **`StateLoader` / `LSM`:**
  - Recovery reads the log forward from the checkpoint and handles short logs and a half-written last record.
  - Recovered entries older than the copy already on disk are dropped.
- **`SegmentService` / `LSMService` / `MergeService`:** segment numbering is synchronised, the merge takes its list of segments under a lock, and the merge keeps the newest version of each key.

## Evidence
Same production-shaped load each time: prodproxy replay, 120 s, about 100 requests per second.

| Run | Keys checked | Missing | Errors | Latency p50 / p95 (ms) |
|---|---|---|---|---|
| Before | 9,020 | **287** | 0.3% | 1 / 2 |
| After (three runs) | 9,020 | **0** | 0 | 1 / 2, 1 / 3, 1 / 2 |

- **Higher load:** at 10× the production rate (180k requests), 0 missing, 0 stale, 0 errors.
- **Merges and restarts:** those replays never ran a merge, so I wrote my own test, `.prodproxy/verify/stress.py`. It wrote 80k keys plus 20k overwrites (3% large), forced a merge of 14 segments, then a burst of overwrites to a few hot keys. It then did a normal stop (SIGTERM), a hard kill (SIGKILL) during writes, and another hard kill. After each restart, all 85,090 acknowledged keys came back at their newest version: 0 missing, 0 stale.

**Limits:**
- The merge and restart test only ran against the fixed code. Building the original in a separate checkout needed git commands that weren't approved, so the comparison with the original is the replay table above.
- I couldn't read the harness's load script, so I didn't run its restart scenario. My own restart test covers that ground.
- prodproxy's fix memory is switched off, so the fix wasn't recorded there.
- `stress.py` and its data are in `.prodproxy/verify/`, which isn't tracked by git. Nothing is committed.

FIX_STATUS: confirmed