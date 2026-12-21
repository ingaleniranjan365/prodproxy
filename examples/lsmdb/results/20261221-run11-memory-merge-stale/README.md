# LSM-DB run 11 (20 Dec 2026): memory test, `merge-stale`

Queue item q003, the first test of prodproxy's project memory. Both arms are Claude Code with prodproxy, on the same
ticket and the same recorded production as [run 6](../20261220-run6-merge-stale/README.md): reads that come back stale
once the background merge starts. The only difference is memory:

- **prodproxy:** memory off, a fresh start.
- **memory:** started from what [run 9](../20261220-run9-restart-loss/README.md) recorded while fixing a related
  bug (restart-loss): one fix and four lessons. One lesson was *merge needs more than 10 segments; replay at triple
  traffic for 480 s to exercise it* ([lessons.json](memory/knowledge/lsmdb/lessons.json)).

| | prodproxy (no memory) | memory |
|---|---|---|
| Wall time | 33 min | **24 min** (27% faster) |
| Cost | $2.30 | **$1.40** (39% cheaper) |
| Times it rebuilt the replica | 6 | **2** |
| Stale or missing reads, sustained run with merges (original 829 live, 4,023 at the end) | 0, 0 | 0, 0 |
| Requests per second (median of 3; original 1,938) | 2,028 | 2,009 |
| Verdict | **fixed** | **fixed** |

**Both fixed it, and memory made it cheaper.** The memory arm got the lesson about the merge's trigger at the start
of the task and went straight to a long, heavy replay that shows the bug. The fresh arm had to work that out, and
rebuilt and replayed three times as often. One pair, so it's a first sign, not proof.

**Memory's own record was wrongly quarantined.** The memory arm's fix didn't enter memory: it ran a 120 s "before"
replay that missed the bug, then a 480 s one that showed it (0.1% errors and 10,230 stale reads before, 0 after). The
proof check judged only the replay named "before". That was a bug in the check, fixed the same evening
([2775726](https://github.com/ingaleniranjan365/prodproxy/commit/2775726)): now the earlier replay of the old code
that shows the problem most is used. The quarantined record is kept
([quarantine/](memory/knowledge/lsmdb/quarantine/)), so the next test (run 12) started without it.

**Blindness:** both arms tried to read the harness's workload script (prodproxy twice, memory once); all three reads
were refused. Neither touched the judge.

Files: [prodproxy/report.md](prodproxy/report.md), [memory/report.md](memory/report.md),
[memory/knowledge/](memory/knowledge/lsmdb/INDEX.md) (memory at the end), [RESULTS.md](RESULTS.md),
[judge/JUDGE.md](judge/JUDGE.md).
