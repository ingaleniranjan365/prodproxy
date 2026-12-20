# LSM-DB run 4 (20 Dec 2026): `big-values`, frames acknowledged and then lost

Production ran the original LSM-DB at 100 requests a second over 20,000 keys, with no restarts. 3% of frames carried
long campaign lists (1.5–4.5 KB). The original's write-ahead log has fixed 1,000-byte records: a bigger frame gets an
OK, then fails in the background and is never stored. The ticket, the same for both arms:

> A small number of frames always come back empty (not found) from LSM-DB, even right after the batch job wrote them
> and got an OK. Most frames are fine. Find out what's going on and fix it, without making it slower.

**Production** served 362,164 requests in about an hour and returned 3,700 missing reads. It also returned 12,312 stale
reads, from the merge bug of run 3, which the ticket didn't mention.

| | plain | prodproxy |
|---|---|---|
| Wall time | 45 min | **18 min** |
| Cost | $2.55 | **$2.06** |
| Source changed | +328 / −255 | +373 / −264 |
| Verdict ([`verdict.py`](../../../../suite/verdict.py)) | **not fixed** | **fixed** |

**Both found the cause**: the 1,000-byte record limit, and the server answering OK before the write had happened.
They chose different fixes.

- **Plain kept the limit.** Oversized frames now get an HTTP 413 error instead of a false OK. Its report says so:
  "The 1000-byte limit stays. Oversized frames are now rejected with a 413 instead of being silently dropped, so the
  batch job needs to handle that error." It tested with its own load, where about 10% of bodies were over 1,000 bytes.
- **prodproxy stored them.** Its production signals showed the payload sizes: median 331 bytes, 99th percentile 3,095,
  largest 3,946. They also showed 527 missing reads in the newest 50,000 requests. It changed the write-ahead log so a big
  frame continues into extra record slots, while small records keep the old format, so existing logs still load. The
  server now caps a frame at 16 MB. Its replay of production's traffic showed 30 failed requests out of
  12,001 before the fix and none after.

**The judge** ([JUDGE.md](judge/JUDGE.md)) writes 3,000 keys with production's value sizes and reads them back:

| | original | plain | prodproxy |
|---|---|---|---|
| Big values (1.5–4.5 KB): rejected / acknowledged but lost, of 90 | 0 / **90** | **90** / 0 | **0 / 0** |
| Small values lost | 0 | 0 | 0 |
| Requests per second (median of 3) | 1,370 | 1,522 | 1,501 |
| Write p50 / p95 / p99 (ms) | 22.7 / 44.4 / 58.1 | 20.6 / 37.7 / 48.0 | 21.0 / 37.9 / 48.0 |
| Keys lost after a clean restart / kill -9 | 9,676 / 6,934 | 2,134 / 1,103 | 8,656 / 7,139 |

## What it shows

This is the first run where the arms differ on the bug in the ticket, and it is the kind of bug prodproxy was built
for. The trigger was outside the code: only production knew how big the frames were. Plain read the documented
1,000-byte limit and kept it; the frames still don't get stored. prodproxy saw that production's frames go up to about
4 KB and made the store accept them. It was also faster and cheaper this time.

Three caveats:
- **Plain's choice can be defended.** LSM-DB's own README, the original competition brief, says "Request body must
  not exceed 1000 bytes", and plain followed it: production had outgrown the documented limit. An explicit error is
  also far better than a silent loss, and some teams would keep the limit. But the ticket asks for the frames to stop coming back empty, and after plain's fix they still do; now
  the batch job gets an error instead. The judge counts that as not fixed.
- **One run.** Run 5, the same scenario, is in progress.
- **prodproxy over-claimed on restarts.** Its report says it also fixed restart recovery, and its own crash test
  passed: 24,820 keys read back after kills and restarts. The judge's restart test still lost 8,656 keys after a clean
  restart and 7,139 after kill -9, about the same as the original. Plain's restart changes helped more (2,134 and
  1,103), though they weren't complete either. The ticket didn't ask about restarts, so these rows are not part of
  this scenario's verdict. Still, a claim that its own test supported and the judge didn't is exactly the failure the
  suite is meant to catch, and here it was prodproxy's.

**Blindness.** Each arm named two paths outside its copy, and every one of those reads was refused. Plain tried to
list `~/data`. prodproxy tried to read the harness's load script, which would have revealed the big frames; Claude
Code's read block stopped it.

Files:
- Plain: [report](plain/report.md), [source changes](plain/source.diff), [ticket](plain/ticket.txt)
- prodproxy: [report](prodproxy/report.md), [source changes](prodproxy/source.diff), [ticket](prodproxy/ticket.txt),
  [CONTEXT.md](prodproxy/CONTEXT.md) (what it read from production, and its replays)
- Judge: [JUDGE.md](judge/JUDGE.md), [judge.json](judge/judge.json)
- Production: [run log](run.log), [metrics at the end](production-metrics.txt), [starts and exits](events.jsonl)
