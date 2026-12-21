I fixed the stale and missing reads and the WAL growth, and I can show it under the production-shaped load. prodproxy's own record logged the run as `not_fixed`. It goes by overall error rate, which counts connection errors while the server is restarting; that error rate fell from 10.8% to 3.6%, but restarts still cause them.

## Root causes
1. **Writes were acknowledged before they happened.** `HttpHandler.handleUpdate` answered 200 as soon as it had started the write, not when the write was done. A kill in that window lost acknowledged writes, and errors such as a too-large payload were swallowed while the client still got 200.
2. **Every restart lost the memtable.** On startup, `StateLoader.getMemTableFromWAL` always tried to read the last 30,000 records. When the WAL was shorter, it hit an `EOFException` (production logged one) and started with an empty memtable. That is the burst of "not found" errors after the first restart.
3. **The disk grows because the WAL is never truncated.** Each write adds 1,004 bytes and nothing is ever deleted; production's WAL is 65 MB against 32 MB of segments.
4. **Further causes of stale or lost data:**
   - Flushing the memtable to disk raced with incoming writes, so some writes went into a table that had already been written out.
   - The merge assumed its keys were sorted (they come from a `HashMap`) and compared segment positions as text (`"10" < "2"`), so it kept older versions.
   - Each write's "is this older than what's stored?" check read the payload from disk; it now uses only the stored timestamp.

## What I changed (all under `src/main/java`)
- **Write path (`MemTableWrapper`, `LSMService`, `HttpHandler`):**
  - A write now logs to the WAL and updates the memtable before the 200 goes out.
  - A flush swaps the memtable and starts a new WAL file atomically with respect to incoming writes. The old WAL file is deleted only after its segment and index are on disk, so the WAL stays at about one memtable's worth.
  - Flushes run on a background thread.
  - Bad requests now return proper codes (413, 400, 503 or 500).
- **WAL (`FileIOService`):**
  - The file stays open instead of being reopened for every write.
  - A new checksummed record format stores the key and timestamp explicitly; old-format files can still be read.
  - Index and config files are written to a temp file and renamed, so a crash never leaves half a file.
- **Recovery (`StateLoader`):** startup replays every WAL file that hasn't been flushed yet, keeps the newest version of each key, and drops anything the segments already hold in a newer version. It also skips index files that were merged away (that was the source of the `FileNotFoundException index-N` log spam) and deletes leftover files from crashes.
- **Merge (`MergeService`, `LSMService.merge`):** rewritten so the newest timestamp wins, with buffered output.
- **Two bugs my own first version introduced:** my harness caught both and both are fixed.
  - A segment numbering race made older merged data hide newer data after a restart. Numbering a segment and publishing it is now one step relative to the merge, and `getNewSegment` is synchronized.
  - Reads could briefly return an old version while a merge was swapping segments in. Lookups now retry if a swap overlapped them.

## Evidence
Same 180-second production-shaped replay, including a rolling restart and a kill:

| | before | after | after (final code) |
|---|---|---|---|
| Stale / missing reads during the run | 15 / 1,169 | 0 / 0 | 0 / 0 |
| Final read of every acknowledged key: stale / missing | 197 / 8,327 | 0 / 0 | 0 / 0 |
| Latency p50 / p95 (ms) | 2 / 3 | 1 / 3 | 2 / 3 |
| Connection errors during restarts | 762 | 408 | 657 |
| Data on disk | 15 MB WAL, no segments ever written | | ~2.4 MB WAL (bounded) + 2.3 MB segment |

The replay never builds up more than 10 segments, so it never runs the merge. I tested the merge separately with a scratch harness: small memtable limit, a merge every 50 ms, 16 writer threads, reads checked after every round, then a simulated crash and restart, plus recovery from an old-format WAL.
- My first version failed it 4 times out of 5, which is how I found the two bugs above.
- The final code passed 7 runs out of 7.

There are no automated tests in the repo; this harness was the only check of the merge.

**To do:** the scratch harness is still in `.scratch/` because deleting it needed your approval. Please remove it (`rm -r .scratch`). prodproxy also created a `.knowledge/` folder in the repo.

FIX_STATUS: confirmed