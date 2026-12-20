# LSM-DB run 6 (20 Dec 2026): `merge-stale`, repeated

Queue item q001: the second run of the merge-stale case, with the same scenario, ticket and judge as
[run 3](../20261220-run3-merge-stale/README.md). Production ran the original LSM-DB at 300 requests a second with no
restarts. It served about 862,000 requests and returned 48,720 stale reads. The bidder read an older campaign list than
the one last written.

| | plain | prodproxy |
|---|---|---|
| Wall time | **17 min** | 27 min |
| Cost | $1.99 | **$1.51** |
| Source changed (src/) | +246 / −195 | +175 / −135 |
| Stale or missing reads, 8-minute sustained run with 9 merges | 0 | 0 |
| Requests per second (median of 3; original 1,692) | 1,512 (−11%) | 1,692 (same) |
| Write p99 (original 45 ms) | 70 ms | 53 ms |
| Verdict ([`verdict.py`](../../../../suite/verdict.py)) | **fixed** | **fixed** |

**Both fixed it.** Both found the same three causes:
- The merge assumed sorted keys and compared segment numbers as text ("10" counted as newer than "2").
- The server replied OK before the write was applied.
- Races in the memtable.

The two fixes are close to each other.

- **Plain was faster to finish** and proved its fix with a stress client it wrote (`.verify/Stress.java`).
- **prodproxy reproduced the bug first.** Its first replay, 90 s long, showed nothing: merges only start once enough
  segments exist. It then replayed 9 minutes at production's rate and saw 237 stale reads during the load and 6,950
  stale keys afterwards. After the fix, the same replay showed 0 and 0, with the same latency.
- **Speed.** Plain's version had about 11% lower median throughput and a higher write p99. That's inside the judge's
  tolerance, which allows 15% slower, so the verdict is still fixed. But the ticket asked for "without making it
  slower". prodproxy's version matched the original.
- **Memory.** prodproxy's attempt to record its fix failed, because project memory is off in blind trials. That's
  intended.

**The judge** ([JUDGE.md](judge/JUDGE.md), [RESULTS.md](RESULTS.md)) kept the original's restart and crash data loss
the same in all three versions. The ticket was about stale reads with no restarts, so neither agent touched recovery.

**Blindness.** Each arm named one path outside its copy, and both reads were refused:
- Plain ran `ls ~/data`, which needed approval and was refused.
- prodproxy tried to read the harness's workload script and was blocked (`blockReadsOutsideWorkingDirectories`).

Files: [plain/report.md](plain/report.md), [prodproxy/report.md](prodproxy/report.md),
[prodproxy/CONTEXT.md](prodproxy/CONTEXT.md), the source diffs, [run.log](run.log) and [verdict.json](verdict.json).
