# LSM-DB run 3 (20 Dec 2026): `merge-stale`, stale reads with no restarts

A new scenario on the same machine and judge. Production ran the original LSM-DB at 300 requests a second over
200,000 keys, half of them reads, with no restarts at all. Once enough segments pile up, the scheduled merge sometimes
keeps an older version of a key. The ticket, the same for both arms:

> Since we moved more traffic onto LSM-DB, the bidder sometimes reads an older campaign list than the one the batch
> job wrote last. There have been no deploys or restarts in that time. Find out what's going on and fix it, without
> making it slower.

**Production** served 847,274 requests over 47 minutes and returned 45,874 stale reads, with no missing reads and no
restarts.

| | plain | prodproxy |
|---|---|---|
| Wall time | **13 min** | 26 min |
| Cost | $1.59 | **$1.15** |
| Tool calls | 43 | 27 (11 of them prodproxy) |
| Source changed | +224 / −159 | +175 / −150 |

**Both found the cause.** The merge walks keys it assumes are sorted but aren't, and breaks ties by comparing segment
numbers as text. Plain found it by reading the code, then wrote its own load test and a direct merge test (2,485 of
3,000 keys stale before, 0 after). prodproxy read production's signals, then replayed production's traffic for 9
minutes, long enough for merges to start (a 2-minute replay didn't reproduce it). The replay showed 9,576 stale keys
before the fix and 0 after.

**The judge** ([JUDGE.md](judge/JUDGE.md)):

| | original | plain | prodproxy |
|---|---|---|---|
| Stale reads, 8-minute steady run with merges | 807 live, 3,536 at the end | **0, 0** | **0, 0** |
| Requests per second (60 s, unthrottled) | 1,446 | 2,018 | 1,611 |
| Write p50 / p95 / p99 (ms) | 21.5 / 39.4 / 51.1 | 15.0 / 27.7 / 39.3 | 18.3 / 35.5 / 49.5 |
| Read p50 / p95 / p99 (ms) | 17.5 / 31.9 / 41.3 | 12.4 / 21.9 / 30.1 | 14.9 / 28.4 / 38.4 |
| Keys lost after a clean restart / kill -9 | 9,677 / 6,940 | 9,677 / 6,938 | 9,678 / 6,937 |

The restart rows are unchanged for all three. That's expected: the ticket says nothing restarted, so neither agent
worked on the restart bugs from runs 1 and 2.

## What it shows

- **Correctness: a tie.** Both versions fixed the merge completely.
- **Speed: plain's version was the faster one.** It removed the shared async pool from the write path, and its
  report said it was faster. prodproxy's version was faster than the original, but slower than plain's.
- **The judge's speed numbers are noisy.** The original measured 1,446 requests per second here, against 1,955 and
  2,104 in runs 1 and 2, on the same code. Differences of about 25% between runs can be noise from the laptop, so the
  judge should repeat its speed test and use the median. That applies to run 1's 39% gap too.
- **For prodproxy's thesis,** this scenario didn't separate the arms. A plain agent reading the code found a bug
  whose cause is visible in the code. prodproxy spent twice as long and cost less.

**Blind:** checked by hand. Plain named no path outside its own copy. prodproxy tried twice to read the load script in
the prodproxy checkout, and both reads were refused.

## Files

| | plain | prodproxy |
|---|---|---|
| Ticket | [ticket.txt](plain/ticket.txt) | [ticket.txt](prodproxy/ticket.txt) |
| The agent's report | [report.md](plain/report.md) | [report.md](prodproxy/report.md) |
| Source changes | [source.diff](plain/source.diff) | [source.diff](prodproxy/source.diff) |
| prodproxy's record | | [CONTEXT.md](prodproxy/CONTEXT.md) |

The judge: [judge.json](judge/judge.json) and the reliability logs for the [original](judge/original-reliability.log),
[plain](judge/plain-reliability.log) and [prodproxy](judge/prodproxy-reliability.log). Production: [run.log](run.log)
and [production-metrics.txt](production-metrics.txt).
