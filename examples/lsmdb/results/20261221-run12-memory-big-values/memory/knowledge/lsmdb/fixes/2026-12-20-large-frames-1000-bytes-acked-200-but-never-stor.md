# Large frames (>1000 bytes) acked 200 but never stored

2026-12-20 · outcome: fixed · kind: input size or shape · commit b43f356

## Task

A small number of frames always come back empty (not found) from LSM-DB, even right after the batch job wrote them and got an OK. Most frames are fine. Objective: reproduce, root-cause, fix without making it slower, and prove the fix.

## Symptoms

A small, fixed set of keys always 404 right after an acknowledged PUT; no error logged for the write.

## How it was reproduced

replay_load 180s scale 1 with no restarts: before had final_check missing 362/11923. A direct PUT of a >1000-byte JSON body (Content-Type: application/json; urllib's default form content-type gives a misleading 400) returns 200 and then GET returns 404.

## Root cause

FileIOService.writeAheadLog threw PayloadTooLargeException for payloads >1000 bytes (fixed 1004-byte WAL slots). The throw happened inside the async write future, and HttpHandler sent 200 as soon as the future was created, without waiting for it, so the write was dropped silently. Production payload p99 is ~3.1KB (BIG_SHARE 3%).

## Fix

WAL records can now span consecutive slots (head slot = full length, continuation slots have header -1), so existing WAL files stay readable. Appends are serialised. StateLoader reassembles multi-slot records and no longer throws EOF when the WAL is shorter than its 30000-slot window. HttpHandler acks only after the WAL append and memtable put complete, and returns 413/500 on failure. Hardening: RW-lock memtable swap with volatile tables and atomic max-timestamp merge, synchronized getNewSegment, failure handler defaults to 500.

## What didn't work

- The first manual probe used urllib's default form content-type, so Vert.x returned 400 (TooLongFormFieldException). That was a probe artifact, not the bug.

## Evidence

```json
{
 "before": {
  "requests": 18001,
  "ok": 17932,
  "error_rate": 0.004,
  "latency_ms": {
   "p50": 1,
   "p95": 2,
   "max": 118
  },
  "target_rps": 100.002,
  "code": "67bfaec7d265",
  "window_ns": [
   1797788875899499000,
   1797789060665058000
  ]
 },
 "after": {
  "requests": 18001,
  "ok": 18001,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 1,
   "p95": 2,
   "max": 117
  },
  "target_rps": 100.002,
  "code": "af22d82c390d",
  "window_ns": [
   1797789238210678000,
   1797789424807524000
  ]
 },
 "production": {
  "events": 50000,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 1.03,
   "p95": 1.44,
   "max": 47.07
  },
  "mean_rps": 100.002
 }
}
```

## Lessons

- Production payload p99 is ~3KB; the WAL used to cap payloads at 1000 bytes.
- HttpHandler used to ack writes before they ran: any exception in the async write path turned into a silent lost write with a 200.
- When probing by hand, send Content-Type: application/json; the form content-type makes BodyHandler return 400 for bodies over 1KB.
- With fewer than 30000 WAL slots, the old StateLoader threw EOFException and dropped the whole memtable on restart.

## Code

- `.knowledge/`
- `src/main/java/com/lsmdb/StateLoader.java`
- `src/main/java/com/lsmdb/entity/MemTableWrapper.java`
- `src/main/java/com/lsmdb/service/FileIOService.java`
- `src/main/java/com/lsmdb/service/SegmentService.java`
- `src/main/java/com/vertx/http/HttpHandler.java`
- `src/main/java/com/vertx/http/HttpRoutes.java`
- `FileIOService.slotsFor`
- `FileIOService.writeAheadLog`
- `HttpHandler.handleUpdate`
- `MemTableWrapper.persist`
- `MemTableWrapper.put`
- `MemTableWrapper.update`
- `SegmentService.getNewSegment`
- `StateLoader.getMemTableFromWAL`
