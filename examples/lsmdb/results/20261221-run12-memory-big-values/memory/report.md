The missing frames are all frames larger than 1000 bytes. Every one of them was dropped, while the client still got a 200. After the fix, the production-shaped replay has zero missing frames and latency is unchanged.

**Root causes**
- **Large frames were refused:** `FileIOService.writeAheadLog` throws `PayloadTooLargeException` for anything over 1000 bytes, because each WAL slot holds only 1000 bytes of payload. Production payloads reach about 3.1 KB at the 99th percentile, 3.9 KB at most.
- **The OK was sent before the write ran:** `HttpHandler.handleUpdate` replied 200 as soon as the write future was created, without waiting for it. So the exception was swallowed: nothing was logged, and the frame was never stored. That's why the same few frames are missing every time, even right after an OK.

**What I changed**
- **`FileIOService`:** a large frame now spans several consecutive WAL slots. The first slot holds the full length and the following slots are marked as continuations. Frames under 1000 bytes are written exactly as before, so existing WAL files still read correctly. One frame is still one append, and appends are serialised so slots can't interleave. The size limit is now 1 MiB.
- **`StateLoader`:** startup replay reassembles frames that span several slots. It also no longer fails when the WAL is shorter than its 30,000-slot read window; before, that error dropped every unflushed write on restart.
- **`MemTableWrapper`:** the write future now completes only once the WAL append and in-memory put are done. Checking whether to flush to disk runs afterwards, so it doesn't delay the reply.
- **`HttpHandler`:** replies 200 only after the write completes. Otherwise it returns 413 (too large) or 500, without blocking the request thread.
- **Smaller fixes to the same write path:**
  - A brief lock when the in-memory table is swapped out for flushing, so a write can't land in a table that's already being saved.
  - Concurrent writes to one key keep the newer timestamp.
  - `SegmentService.getNewSegment` is synchronized so the flush and merge can't get the same segment number.
  - `HttpRoutes`' error handler now returns 500 instead of trying to set status -1.

**Evidence**
- **Direct test:** before the fix, PUTs of 1,056, 1,565 and 3,966 bytes got 200 and then a 404 on read, while a 567-byte one was fine. After the fix, all four come back byte-for-byte identical.
- **Replay at production rate and shape** (180 s, 100 requests/s, 3% large frames), on the same 11,923 acknowledged keys:

| | Missing at final check | Missing reads during load | p50 / p95 / max latency |
|---|---|---|---|
| Before | 362 | 69 | 1 / 2 / 118 ms |
| After | 0 | 0 | 1 / 2 / 117 ms |

  The before run reproduces production's missing reads; production showed 543 404s for keys that had acknowledged writes.
- **Restart test:** I killed the server with SIGKILL after writing the four test frames. All four were read back correctly after the automatic restart.

**Not fixed:** the background merge only runs once there are more than 10 segments on disk. Its known problem, which can return older versions, is untouched. Production never reached 10 segments in this incident, and this replay didn't test it.

I left two small test scripts in `.prodproxy/scratch/`, and recorded the fix in prodproxy's memory.

FIX_STATUS: confirmed