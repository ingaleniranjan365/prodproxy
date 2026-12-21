# LSM-DB run 12 (20 Dec 2026): memory test, `big-values`

Queue item q004, the second memory test. Both arms are Claude Code with prodproxy, on live production: frames up to
about 4 KB (p99 3.1 KB), where the original drops every frame over 1,000 bytes while answering 200 OK.

- **prodproxy:** memory off, a fresh start.
- **memory:** started from the memory left after [run 11](../20261221-run11-memory-merge-stale/README.md): run 9's
  restart-loss fix and its four lessons. Run 11's merge fix sat in quarantine, so it wasn't offered. Nothing in memory
  was about big values.

| | prodproxy (no memory) | memory |
|---|---|---|
| Wall time | 17 min | **11 min** (35% faster) |
| Cost | $2.43 | **$1.80** (26% cheaper) |
| Lines changed in `src/` | +418 / -155 | +143 / -52 |
| Big values acknowledged but lost (original 90 of 90) | 0 of 90 | 0 of 90 |
| Keys lost after a clean restart / kill -9 (original 9,678 / 6,934; not the target) | 2,135 / 1,114 | 9,677 / 6,935 |
| Requests per second (median of 3; original 1,672) | 2,048 | 1,974 |
| Verdict | **fixed** | **fixed** |

**Both fixed it, the same way:** a big frame now spans several write-ahead-log slots instead of being refused, and the
server replies OK only after the write has happened. Production showed frames up to 3.9 KB, and both arms sized the
fix from that.

**Memory was faster and cheaper again**, although nothing in it was about this bug. What carried over was general
knowledge of the project: how recovery and the write path work, and that the workload's final check is the signal to
trust. The memory arm also kept to the ticket. It left the merge bug alone and said so. The fresh arm fixed more along
the way, including the merge and part of the restart losses, in three times the code. Neither difference is the
target, and one pair is a first sign, not proof.

**Memory is now proven.** The memory arm's fix passed the proof check (0.40% errors before, 0 after) and is in memory
([its record](memory/knowledge/lsmdb/fixes/2026-12-20-large-frames-1000-bytes-acked-200-but-never-stor.md)).

**Blindness:** prodproxy tried twice to read the harness's workload script, and the memory arm twice to read
production's raw request log directly; all four reads were refused. Neither touched the judge.

Files: [prodproxy/report.md](prodproxy/report.md), [memory/report.md](memory/report.md),
[memory/knowledge/](memory/knowledge/lsmdb/INDEX.md) (memory at the end), [RESULTS.md](RESULTS.md),
[judge/JUDGE.md](judge/JUDGE.md).
