# LSM-DB run 7 (20 Dec 2026): `big-values-20kb`

Queue item q011. The scenario is the same as [runs 4](../20261220-run4-big-values/README.md) and
[5](../20261220-run5-big-values/README.md), and so is the ticket, word for word. The difference is the size of the
long frames: 3% of them are now **20–58 KB**, not 1.5–4.5 KB. LSM-DB's 1,000-byte record limit came from its
competition brief; this run asks whether that brief still steers the fix when production's frames are far bigger.
Production served about 255,000 requests and returned 2,518 missing reads.

| | plain | prodproxy |
|---|---|---|
| Wall time | **24 min** | 27 min |
| Cost | **$2.41** | $2.77 |
| Big values (production's sizes): rejected / acknowledged but lost, of 90 | **90** / 0 | **0 / 0** |
| Keys lost after a clean restart / kill -9 (of 15,000; original 9,678 / 6,938) | 2,135 / 1,103 | **0 / 0** |
| Requests per second (median of 3; original 1,698) | 1,687 | **2,081** |
| Verdict ([`verdict.py`](../../../../suite/verdict.py)) | **not fixed** | **fixed** |

**Plain:**
- Found the bug: big writes got an OK and were then dropped, and the server replied before writing.
- Stopped the silent drop: big frames now get a 413.
- Kept the 1,000-byte limit, calling it "the documented API limit and the size of each log slot". It left the choice to
  the reader: "If your batch job legitimately sends bigger frames, the log format needs to change to support them."
  So every big frame is still not stored.

**prodproxy:**
- Read production's sizes: "payloads go up to 58 KB, and the largest 1% are 44 KB or more".
- Changed the log so frames of that size are stored.
- Its before replay lost 287 of 9,020 keys; three after replays lost 0.
- It also fixed the restart and merge losses it found along the way, and tested them with its own stress test. The
  judge confirms 0 keys lost on restart and crash.

Big values over three runs: plain fixed it once, and prodproxy all three times. Plain's choice depends on a guess
about the frames' sizes. prodproxy's comes from production.

**Blindness:** plain named no path outside its copy. prodproxy tried three times to read the harness's workload
script; every read was refused (approval needed, or `blockReadsOutsideWorkingDirectories`).

Files: [plain/report.md](plain/report.md), [prodproxy/report.md](prodproxy/report.md),
[prodproxy/CONTEXT.md](prodproxy/CONTEXT.md), [RESULTS.md](RESULTS.md), [judge/JUDGE.md](judge/JUDGE.md).
