I found three bugs and fixed them. Replaying production's traffic against a local copy of the service gave 9,576 stale keys before the fix and 0 after, with no change in typical latency.

## Root causes
1. **Merge kept the wrong version (the main cause).** A background job merges the data files on disk about once a minute. It is written as a sorted merge, but the lists of keys it walks are not sorted, so copies of the same key don't end up next to each other. Whichever copy it reaches last wins, and often that is an older one. On top of that, its tie-break compares file positions as text (`"10" < "2"`), and it never looks at timestamps. This only starts once there are more than 10 data files, about 70k writes in. That's why it appeared as traffic grew, with no deploy or restart involved.
2. **Writes were acknowledged before they were applied.** `HttpHandler.handleUpdate` replied 200 as soon as the write was queued, not when it finished. A read right after the 200 could still return the old value, and a failed write was also reported as success.
3. **Writes could be lost in two places in memory.**
   - When the in-memory table is saved to disk, a write in flight could land in the table after it had already been copied. That write was then dropped.
   - Two writes to the same key could both pass the "is this newer?" check, so the older one could overwrite the newer one.

## What I changed
- **`MergeService.java`**: rewrote the merge. For each key it keeps the copy with the latest timestamp, and on a tie the copy from the newest file. It also now keeps each source file open and writes the output through a buffer, instead of opening and closing files for every record.
- **`LSMService.merge`**: merged files are now removed from the in-memory list by object identity. Before, it compared whole indexes, which was slow and could match the wrong file.
- **`HttpHandler.handleUpdate`**: replies 200 only after the write is applied; a failed write now returns an error.
- **`MemTableWrapper.java`**:
  - A read/write lock means the table can only be swapped out when no write is in progress, and saving it to disk happens outside the lock.
  - The newer-than check and the store are now one atomic step per key.
  - The fields the threads share are now `volatile`, so every thread sees the current table.
  - The write path checks timestamps from the index alone instead of reading data from disk.
  - A read now retries once if a merge deletes a data file at the moment it is being read.
  - I removed the unused `persistCopy`.

## Evidence
Production shows 2,595 stale reads in its last 50k requests and 7,050 in total, with no missing reads and no restarts. The first 2-minute replay didn't reproduce it, because merges hadn't started yet. So I ran 540s at production's rate (300 req/s), with the same load before and after the fix:

| | stale reads during load | final check of 111k written keys | errors | p50 / p95 |
|---|---|---|---|---|
| before | 283 | **9,576 stale**, 0 missing | 0.2% | 1 / 2 ms |
| after | 0 | **0 stale**, 0 missing | 0% | 1 / 2 ms |

- **Merges did run in the "after" replay:** 25 merge runs are logged in total, and the data directory shows merged-away and consumed file numbers.
- **Latency:** p50 and p95 are unchanged. The single slowest request went from 28 to 55 ms; that's one request, and I didn't look into it further.
- **Server log:** no new errors. There's one `NoClassDefFoundError` at 05:01:20; it came from the old server shutting down while the rebuild replaced its jar.

The build passes (`./gradlew shadowJar`). I only changed files under `src/` and didn't touch `.prodproxy/answers.yaml`. Nothing is committed yet.
