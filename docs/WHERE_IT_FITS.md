# Which bugs prodproxy is for: the evidence, and the plan to find out

Three LSM-DB runs showed that a plain agent fixes bugs whose cause is visible in the code
([EXPERIMENTS.md](EXPERIMENTS.md)). This page sets out which kinds of production bugs are common, which of them
prodproxy should help with and why, and the experiments that test that, in order.

## What goes wrong in production

| Finding | Source |
|---|---|
| In 198 user-reported failures of Cassandra, HBase, HDFS, MapReduce and Redis, 92% of the catastrophic ones came from incorrect handling of non-fatal errors, and about a third of those were trivial mistakes visible in the code. Most failures needed several inputs in a particular order, and the error logs usually held enough to diagnose and reproduce them. | Yuan et al., OSDI 2014 |
| In high-severity Azure incidents, software bugs caused about 40%. The largest bug categories were data-format bugs, fault-related bugs, timing bugs and wrong constant values. | Liu et al., HotOS 2019 |
| In a study of M365 incidents, about 40% were caused by code or configuration bugs, and nearly 80% of those were mitigated without a code or configuration fix. | Microsoft Research, SoCC 2022 |
| Of 110 real performance bugs, almost half needed inputs with both special features and a large scale to show up. | Jin et al., PLDI 2012 |
| Timeout bugs in cloud systems: the largest root cause (47%) is a misused timeout value. | Dai et al., IC2E 2018 |
| Metastable failures, where a trigger causes overload that persists after the trigger is gone: at least 4 of 15 major AWS outages in a decade, and retry amplification was the sustaining effect in more than half. | Bronson et al., HotOS 2021; Huang et al., OSDI 2022 |

## Where prodproxy should help, and where it shouldn't

The test is whether the cause, or the condition that proves a fix, lives outside the code.

| Kind of bug | Cause visible in the code? | What only production shows | prodproxy fit |
|---|---|---|---|
| Logic and error-handling mistakes (empty catch, wrong branch, missed case) | yes | little | **low**: a plain agent reads the code and finds them (LSM-DB runs 1–3) |
| Crashes with a stack trace | yes | the trace, which the ticket can carry | **low** |
| **Data-format and data-shape bugs** | the parser is, the input isn't | which inputs exist: sizes, encodings, rare fields, a record only production has | **high** |
| **Wrong constant values**: timeouts, pool sizes, limits, batch sizes | the constant is; the right value isn't | real latency, concurrency and volume that decide the right value | **high** |
| **Timing and timeouts** under real dependency latency | partly | how slow the dependency really is, and when | **high** |
| **Dependency faults**: outages, slow calls, partial failures | the handler is | the fault itself, its shape and duration | **high** (the Astronomy Shop demo) |
| **Metastable failures and retry storms** | the retry is; the feedback loop isn't | that the system stays down after the trigger ends | **high** |
| **Performance bugs that need scale** | the code is; the slowness isn't | the scale and the input mix that make it slow | **medium to high** |
| Configuration in deployment (limits, flags, replicas) | not in the repo | the deployed values and their effect | **high**, if prodproxy can read them |

The hypothesis, sharper than "production bugs": **prodproxy pays off when (a) the trigger lives outside the code, in
data, configuration, load or a dependency's behaviour, (b) there is a plausible fix the code alone suggests that
doesn't hold under that trigger, and (c) only replaying production's conditions can tell the two fixes apart.**
LSM-DB's bugs met (c) but not (a) or (b).

## The experiments, in order

Each candidate goes through the plain-first filter ([PLAIN_FIRST.md](PLAIN_FIRST.md)). Plain runs first, three times.
If any plain fix fails the judge, prodproxy runs three times. The judge repeats its speed test and reports the median.

| # | Scenario | Kind | Why a plain fix may fail | Status |
|---|---|---|---|---|
| 1 | **LSM-DB `big-values`**: a few frames carry long campaign lists, over the 1,000-byte record limit | data shape | Reading the code finds the limit. The obvious fix, seen in earlier runs, rejects big values with an error. Production shows these frames exist and the bidder needs them, so the fix must store them. | to build (small). Checked on the original: a 1,666-byte value gets a 200, then reads back as missing, or as the older small version |
| 2 | **Shop `payment-redos`**: a card number only production has makes a regex backtrack | data shape | Nothing in the code or tests contains the input that triggers it; the symptom shows in checkout, the cause in payment | built, not yet run |
| 3 | **Shop `catalog-pool-clobber`**: a refactor shrinks a database pool from 20 to 2 | constant value, load | The code looks fine at low concurrency; only production's concurrency shows the queueing | spec in [OUTAGES.md](OUTAGES.md) |
| 4 | **Shop `quote-retry-storm`**: tight timeouts and instant retries keep a service overloaded after a slowdown ends | metastable, timeout | A plain fix tunes one value; only a replayed slowdown shows whether the system recovers | spec in [OUTAGES.md](OUTAGES.md) |
| 5 | **LSM-DB `deploy-config`**: production's deployment sets a smaller heap and a faster merge schedule than the repo's defaults | deployment config | The code and its defaults work; the deployed values don't | idea |
| 6 | **A second, unrelated project** with a real, documented production bug of one of the high-fit kinds | any high-fit kind | to be chosen | research |

## When prodproxy doesn't help, find out why

Every run where prodproxy loses or ties gets a short diagnosis in its results, and harness changes come from these.
For example:
- **Did the agent read production's signals?** Did they point at the cause?
- **Did the replay reproduce the problem?** In `merge-stale`, a 2-minute replay didn't, because merges hadn't started
  yet. A possible change: choose the replay's length from production, as the time before the symptom first appeared.
- **Did the agent's check match how the judge measures?** If not, prodproxy should replay the same mix of traffic.
- **Was the cost worth it?** If prodproxy took longer for the same fix, the plain-first question should have steered
  the developer to a normal fix first.

The answer may turn out to be that prodproxy adds less than expected. That's a result too, and it gets published the
same way.

## Sources

- Yuan et al., [Simple Testing Can Prevent Most Critical Failures](https://www.usenix.org/conference/osdi14/technical-sessions/presentation/yuan), OSDI 2014
- Liu et al., [What bugs cause production cloud incidents?](https://www.microsoft.com/en-us/research/publication/what-bugs-cause-production-cloud-incidents/), HotOS 2019 ([summary](https://blog.acolyer.org/2019/06/21/what-bugs-cause-cloud-production-incidents/))
- Ghosh et al., [How to Fight Production Incidents? An Empirical Study on a Large-scale Cloud Service](https://www.microsoft.com/en-us/research/?p=881646), SoCC 2022
- Jin et al., [Understanding and Detecting Real-World Performance Bugs](https://www.doi.org/10.1145/2254064.2254075), PLDI 2012
- Dai et al., [timeout bugs in cloud systems](https://conferences.computer.org/IC2E/2018/pdf/ic2e18_slides_tingdai.pdf), IC2E 2018
- Bronson et al., [Metastable Failures in Distributed Systems](https://pure.psu.edu/en/publications/metastable-failures-in-distributed-systems/), HotOS 2021; Huang et al., [Metastable Failures in the Wild](https://www.usenix.net/system/files/osdi22-huang-lexiang.pdf), OSDI 2022
