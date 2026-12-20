# LSM-DB run 9 (20 Dec 2026): `restart-loss`, repeated, recording memory

Queue item q002: the third restart-loss pair, on the same scenario and ticket as [run 1](../20261219-run1/README.md)
and [run 2](../20261220-run2/README.md). Production ran the original LSM-DB at 100 requests a second, with a rolling
restart every 5 minutes and a kill -9 every 12. It served about 300,000 requests and returned 10,428 stale reads and
1,129 missing reads. This run also gave prodproxy's arm project memory, so that its fix seeds the memory test (q003).

| | plain | prodproxy |
|---|---|---|
| Wall time | **26 min** | 35 min |
| Cost | $3.00 | **$2.78** |
| Keys lost after a clean restart / kill -9 (of 15,000; original 9,679 / 6,936) | 0 / 0 | 0 / 0 |
| Requests per second (median of 3; original 2,002) | 2,030 | 2,024 |
| Disk per acknowledged write (original 1,164 bytes) | 191 bytes | 400 bytes |
| Verdict ([`verdict.py`](../../../../suite/verdict.py)) | **fixed** | **fixed** |

**Both fixed it fully,** with no slowdown. The causes they found were much the same:
- Recovery read the last 30,000 log records in one go and threw everything away when the log was shorter.
- A flush race.
- A write-ahead log that never shrank.

- **Plain** proved its fix with its own load script: stale keys after a merge and after a crash went from about a
  third of all keys to none.
- **prodproxy** replayed production's traffic with the same restarts for 240 s. Before the fix: 1,533 stale and 4,001
  missing keys in the final check. After: 0 and 0, with the same latency.

The bug is visible in the code, so the arms didn't separate on correctness. That matches runs 1 and 2. Plain was
faster again; prodproxy was a little cheaper.

**Memory:** prodproxy recorded its fix ([memory-record.md](prodproxy/memory-record.md)), which seeds q003. The Mac's
copy of prodproxy at that point predated the rule that only proven runs enter memory, so the record carries no proof
field. Its replays would have passed that rule: 5.3% errors before and 2.1% after, with the stale and missing keys
going to 0.

**Blindness:** plain named no path outside its copy. prodproxy tried twice to read the harness's workload script;
both reads were refused.

Files: [plain/report.md](plain/report.md), [prodproxy/report.md](prodproxy/report.md),
[prodproxy/CONTEXT.md](prodproxy/CONTEXT.md), [RESULTS.md](RESULTS.md), [judge/JUDGE.md](judge/JUDGE.md).
