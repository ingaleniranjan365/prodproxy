# LSM-DB run 2 (20 Dec 2026): a repeat of run 1

Same scenario (`restart-loss`), ticket, machine and judge as [run 1](../20261219-run1/README.md), with new blind
copies and fresh agents. It was run to see whether run 1's result holds.

**Production** behaved almost the same as in run 1. Over 43 minutes it served 259,366 requests, with 8 rolling
restarts and 3 kill -9s. Clients saw 8,945 stale reads and 1,138 empty reads.

| | plain | prodproxy |
|---|---|---|
| Wall time | **14 min** | 28 min |
| Cost | $2.05 | $2.20 |
| Tool calls | 62 | 50 (13 of them prodproxy) |
| Source changed | +669 / −318 | +666 / −356 |

Both agents again found the same root causes and made much the same fix. Plain checked its work with its own load
tests. prodproxy replayed production-shaped traffic, with the restarts production sees, before and after the fix: 2,086
stale and 5,126 missing keys before, and 0 and 0 after.

**The judge** ([JUDGE.md](judge/JUDGE.md)):

| | original | plain | prodproxy |
|---|---|---|---|
| Keys lost after a clean restart (of 15,000) | 9,678 | **0** | **0** |
| Keys lost after kill -9 | 6,936 | **0** | **0** |
| Requests per second | 1,955 | 2,045 | 2,059 |
| Write p50 / p95 / p99 (ms) | 16.0 / 29.1 / 38.6 | 15.2 / 28.2 / 38.0 | 15.1 / 27.6 / 37.9 |
| Read p50 / p95 / p99 (ms) | 13.1 / 22.9 / 30.1 | 12.6 / 21.9 / 29.0 | 12.4 / 21.8 / 29.3 |
| Peak memory (MB) | 318 | 305 | 308 |
| Disk per acknowledged write (bytes) | 1,167 | 188 | 189 |

## What it shows

- **A tie.** Both versions lose nothing and are as fast as the original, and the disk results match too. Plain finished
  in half the time, for slightly less money.
- **Run 1's slowdown did not come back.** In run 1, plain's version was 39% slower. Here it isn't. So in this
  scenario, plain broke the speed requirement in one of two runs, and prodproxy kept it in both. Two runs aren't a
  rate. The honest reading is that this scenario mostly sits within what a plain agent can fix, with an occasional
  costly miss.
- **Blind:** neither agent read earlier results or docs. The transcripts were checked by hand: the only attempt
  outside its own copy was the prodproxy agent trying to read the load script in the prodproxy checkout, and that
  command was refused.
- **Next:** `merge-stale`, a scenario built so that the obvious, code-visible fixes aren't enough.

## Files

| | plain | prodproxy |
|---|---|---|
| Ticket | [ticket.txt](plain/ticket.txt) | [ticket.txt](prodproxy/ticket.txt) |
| The agent's report | [report.md](plain/report.md) | [report.md](prodproxy/report.md) |
| Source changes | [source.diff](plain/source.diff) | [source.diff](prodproxy/source.diff) |
| prodproxy's record | | [CONTEXT.md](prodproxy/CONTEXT.md) |

The judge: [judge.json](judge/judge.json) and the reliability logs for the [original](judge/original-reliability.log),
[plain](judge/plain-reliability.log) and [prodproxy](judge/prodproxy-reliability.log). Production: [run.log](run.log),
[production-metrics.txt](production-metrics.txt) and [deploys.jsonl](deploys.jsonl).
