# LSM-DB runs l04 and l05 (21 Dec 2026): merge-stale, the second bug in a memory chain

The merge-stale case (old values read after a background merge), with each arm starting from what it remembered after
fixing restart-loss in [l01](../20261221-l01-restart-loss-memory/README.md) (the frozen seed `lsmdb-1`; each run checks
its starting memory against the seed's hashes). l05 repeated l04 from the same seed.

| | plain + memory | prodproxy + memory |
|---|---|---|
| l04: time, cost | 13 min, $1.54 | 23 min, $1.49 |
| l05: time, cost | 23 min, $1.96 | 32 min, $2.28 |
| Stale reads in the 8-minute run with merges (original 753, then 692 live) | 0 and 0 | 0 and 0 |
| l04: requests per second (original 1,711) | **618** | **1,160** |
| l05: requests per second (original 1,030) | 1,103 | 1,071 |
| Verdict | regressed (too slow), then fixed | regressed (too slow), then fixed |

**Both stopped the stale reads both times.** In l04 both versions were slower than the judge allows (85% of the
original's speed); plain far more so. In l05 both kept the speed. Earlier runs of this bug with memory off kept the
speed every time, so the l04 slowdown may come from the remembered restart-loss work, or from chance; two runs can't
tell.

**The speed numbers are noisy here.** The original, the same code each time, measured 1,711 requests a second in l04
and 1,030 in l05; during l05's judging the Mac was also building software. The 85% rule compares each fix with the
original measured in the same run, which limits the damage, but a single speed verdict from these runs is weak
evidence.

Run l05 is in [20261221-l05-merge-stale-chain](../20261221-l05-merge-stale-chain/).
