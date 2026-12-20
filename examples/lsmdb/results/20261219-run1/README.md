# LSM-DB run 1 (19 Dec 2026): plain Claude Code vs Claude Code with prodproxy

One run per arm, on an Intel MacBook Pro (16 GB). Model: Claude Opus 5.5 in Claude Code, headless, blind trial
copies. The setup is in [../../README.md](../../README.md) and the reasoning in
[docs/PLAIN_FIRST.md](../../../../docs/PLAIN_FIRST.md).

## What happened

**Production.** The original LSM-DB ran as production for 46 minutes: 15 of warm-up, then 31 while the agents worked.
It served 277,255 requests of the frame-to-campaigns workload, with 9 rolling restarts and 3 kill -9s. Clients saw
8,088 stale reads and 1,134 empty reads, and the write-ahead log grew to 186 MB.
([run.log](run.log), [production-metrics.txt](production-metrics.txt))

**The agents.** Both arms got the same ticket ([plain/ticket.txt](plain/ticket.txt)), and neither ticket mentions
observability:

> Some reads from LSM-DB in production come back stale or empty, and its disk keeps growing. Find out what's going
> on and fix it, without making it slower.

| | plain | prodproxy |
|---|---|---|
| Wall time | 31 min | 31 min |
| Cost | $2.63 | $3.42 |
| Tool calls | 61 | 81 (12 of them prodproxy) |
| Source changed | 10 files, +734 / −394 | 9 files, +660 / −351, and a 204-line durability test |

Both agents found the same root causes:
- recovery throws the memtable away when the log is short or ends in a half-written record;
- merges pick versions by position, comparing segment numbers as strings;
- writes land in a memtable that is being flushed;
- a non-atomic timestamp check;
- an HTTP 200 before the write;
- a log that is never truncated.

Both rewrote the same parts: a write-ahead log per memtable with checksums, atomic writes to the same key, a merge
that keeps the newest copy, and an acknowledgement only after the write.

How they checked their work differed:
- **Plain** wrote its own Java load test, which was write-heavy, used a 256 MB heap and ran merges and a kill -9. Its
  report says the fixed version is *faster*: 9.5k / 16.7k writes per second against 7.6k / 9.7k.
- **prodproxy** read production's request log, server log and restarts. Production's log showed the
  `java.io.EOFException` after each restart. It then replayed production-shaped traffic, with a rolling deploy and a
  kill -9, against a replica before and after the fix (0 missing and 0 stale after, against 6,573 missing before),
  and once more at 3× production's rate. Its report says latency is *unchanged*.

**The judge** ([judge/JUDGE.md](judge/JUDGE.md)) ran on the same machine after production had stopped, one version
after another. Neither agent saw it.

| | original | plain | prodproxy |
|---|---|---|---|
| Keys lost after a clean restart (of 15,000) | 9,676 | **0** | **0** |
| Keys lost after kill -9 | 6,935 | **0** | **0** |
| Requests per second (mixed, 32 clients) | 2,104 | **1,285** | 2,104 |
| Write p50 / p95 / p99 (ms) | 14.6 / 28.6 / 38.6 | **23.7 / 47.0 / 63.5** | 14.5 / 28.4 / 40.5 |
| Read p50 / p95 / p99 (ms) | 11.8 / 22.0 / 29.4 | **18.7 / 36.9 / 50.1** | 11.8 / 22.4 / 31.8 |
| Peak memory (MB) | 329 | 314 | 307 |
| Disk per acknowledged write (bytes) | 1,187 | 271 | 186 |

## What it shows

- **Data loss: a tie.** Both versions lose nothing after a clean restart or a crash at 15,000 keys. Plain Claude
  Code found and fixed every data-loss bug without production signals.
- **Speed: plain's confident claim was wrong.** The ticket said "without making it slower". Plain's version serves
  39% fewer requests per second, and its p95 latency is about 65% higher for writes and 67% higher for reads. Its own
  report said the opposite, because its own test measured a different workload. prodproxy's version is as fast as the
  original. Its check, production-shaped mixed traffic, matched how the judge measured. That's the plain-first
  pattern: a fix the model was sure of failed a requirement, and the production-shaped check caught what the model's
  own test missed. Why plain's version is slower hasn't been looked into yet.
- **Cost:** prodproxy cost 30% more ($3.42 against $2.63) for the same wall time.
- **Leftovers:** plain left its load test and its output in a `.work/` folder: 25 files, about 164,000 lines of key
  dumps. That's why the raw diff count was 166,980 lines. Both arms also left `build/` and `.gradle/` folders,
  because LSM-DB has no `.gitignore` for them. The real source changes are about the same size in both arms
  ([plain/source.diff](plain/source.diff), [prodproxy/source.diff](prodproxy/source.diff)).

## Limits

- **Not repeated.** In [run 2](../20261220-run2/README.md), a repeat, plain's version kept the original's speed. So
  the speed regression here happened in one run of two. The judge's speed test also proved noisy: the original
  measured between 1,446 and 2,104 requests per second across runs 1 to 3, so it now repeats the test and reports the
  median.

- **One run per arm.** It shows what happened, not a rate. Another run could go differently.
- **Judge client.** The judge's client is Python, and the original and prodproxy's version both hit 2,104 requests
  per second. That is probably the client's ceiling. So "as fast as the original" means "not slower up to what the
  client can push". Plain's version stayed well below that ceiling.
- **Built for the test.** The production stand-in, the workload and the judge were all written for this experiment.
  Both arms used the same production; only the prodproxy arm could read it.

## Files

| | plain | prodproxy |
|---|---|---|
| Ticket | [ticket.txt](plain/ticket.txt) | [ticket.txt](prodproxy/ticket.txt) |
| The agent's report | [report.md](plain/report.md) | [report.md](prodproxy/report.md) |
| Source changes | [source.diff](plain/source.diff) | [source.diff](prodproxy/source.diff) |
| prodproxy's record | | [CONTEXT.md](prodproxy/CONTEXT.md) |

The judge: [JUDGE.md](judge/JUDGE.md), [judge.json](judge/judge.json) and the reliability logs for the
[original](judge/original-reliability.log), [plain](judge/plain-reliability.log) and
[prodproxy](judge/prodproxy-reliability.log). Production: [run.log](run.log),
[production-metrics.txt](production-metrics.txt) and [deploys.jsonl](deploys.jsonl) (when it restarted).
