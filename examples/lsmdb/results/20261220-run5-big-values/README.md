# LSM-DB run 5 (20 Dec 2026): `big-values`, repeated

The same scenario, ticket, machine and judge as [run 4](../20261220-run4-big-values/README.md). Production ran the
original LSM-DB at 100 requests a second, with 3% of frames 1.5–4.5 KB. It served 301,664 requests in about 50
minutes and returned 3,013 missing reads (and 9,220 stale reads from the merge bug, which the ticket didn't mention).

| | plain | prodproxy |
|---|---|---|
| Wall time | 35 min | **17 min** |
| Cost | $3.85 | **$2.23** |
| Source changed | +479 / −278 | +547 / −329 |
| Verdict ([`verdict.py`](../../../../suite/verdict.py)) | **fixed** | **fixed** |

**Both fixed it this time.** Both found the 1,000-byte limit in the write-ahead log, and the server saying OK before the
write happened.

- **Plain raised the limit to 1 MiB.** Its report names the choice as an assumption: "This assumes your frames should
  be stored rather than rejected; if you'd rather keep the 1000-byte limit, change `MAX_PAYLOAD_BYTES` in
  `FileIOService` and oversized writes will get a 413."
- **prodproxy stored them again,** for the same reason as in run 4. Its production signals showed payloads up to 3,946
  bytes (99th percentile 3,094) and 528 missing reads. Its replay showed 30 failed requests out of 12,001 before the fix
  and none after.

**The judge** ([JUDGE.md](judge/JUDGE.md)):

| | original | plain | prodproxy |
|---|---|---|---|
| Big values (1.5–4.5 KB): rejected / acknowledged but lost, of 90 | 0 / **90** | **0 / 0** | **0 / 0** |
| Small values lost | 0 | 0 | 0 |
| Requests per second (median of 3) | 1,133 | 1,533 | 1,617 |
| Write p50 / p95 / p99 (ms) | 28.0 / 51.1 / 63.6 | 20.7 / 35.0 / 43.7 | 19.6 / 33.4 / 42.0 |
| Keys lost after a clean restart / kill -9 | 9,678 / 6,940 | 2,135 / 1,109 | **0 / 0** |

## What runs 4 and 5 show together

| | Run 4 | Run 5 |
|---|---|---|
| Plain | kept the limit (frames rejected): **not fixed**, 45 min | raised the limit, as an assumption: **fixed**, 35 min |
| prodproxy | stored the frames, from production's sizes: **fixed**, 18 min | stored the frames, from production's sizes: **fixed**, 17 min |

- **The key decision was a guess for plain, and evidence for prodproxy.** Should big frames be stored or rejected? The
  code can't answer that; only production's frame sizes can. Plain made opposite choices on the same ticket. prodproxy
  saw production's sizes and made the same choice both times.
- **prodproxy was about twice as fast and cheaper both times** in this scenario: 17–18 minutes against 35–45, and
  $2.06–2.23 against $2.55–3.85.
- **Restarts, outside the ticket:** in run 4, prodproxy claimed restart fixes that the judge didn't confirm. In run 5
  its restart claim held (0 keys lost after a clean restart or kill -9). Plain's restart changes helped partly in both
  runs (about 2,100 and 1,100 keys still lost).
- Two runs are still few. The pattern is what the suite was built to look for: a trigger outside the code, a code-only
  fix that depends on a guess, and evidence that settles the guess.

**Blindness.** Plain tried twice to list `~/data` and prodproxy once to read outside its copy; all three reads were
refused.

Files:
- Plain: [report](plain/report.md), [source changes](plain/source.diff), [ticket](plain/ticket.txt)
- prodproxy: [report](prodproxy/report.md), [source changes](prodproxy/source.diff), [ticket](prodproxy/ticket.txt),
  [CONTEXT.md](prodproxy/CONTEXT.md)
- Judge: [JUDGE.md](judge/JUDGE.md), [judge.json](judge/judge.json)
- Production: [run log](run.log), [metrics at the end](production-metrics.txt), [starts and exits](events.jsonl)
