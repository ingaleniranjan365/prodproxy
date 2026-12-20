# Plain first: when prodproxy is worth it

prodproxy's loop is expensive. It reads production's signals, builds a replica, replays production-shaped load and
replays it again after the fix. Many bugs don't need that: a frontier model reading the code fixes them faster on its
own. prodproxy earns its cost on the bugs where that confident fix turns out to be wrong.

So prodproxy suggests **trying a normal fix first**, and leaves the choice to the developer. It doesn't ask for
proof that a normal fix failed, and it doesn't judge that proof. Checking evidence would add work to every task, and
the developer knows better than prodproxy what they have already tried.

## In the harness

When a task starts, the agent puts this choice to the developer:

> prodproxy is the heavy option. It reads your production signals, rebuilds the service locally, replays
> production-shaped traffic against it, and keeps fixing and replaying until the fix holds under that traffic. That
> takes longer and uses more tokens than a normal fix, but it finds what code reading and unit tests miss. Most bugs
> don't need it, so we suggest trying a normal fix first and coming back if it doesn't hold. Go ahead with prodproxy
> now, or try a normal fix first?

If the developer chooses prodproxy, the agent calls `start_task` again with `go_ahead=true`, and the heavy tools
unlock for that task. If they want a normal fix first, the agent makes it without prodproxy's tools. A new task asks
again.

| `PRODPROXY_PLAIN_FIRST` | Before the developer chooses prodproxy |
|---|---|
| `ask` (default) | `collect_production_signals`, `production_logs`, `start_replica` and `replay_load` refuse, and return the question to ask. |
| `advise` | The agent still asks, but nothing is blocked. |
| `off` | No question. The with/without experiments use this, because their arms must be independent. |

The wording is a first draft. LSM-DB run 1 gave the first numbers behind it: prodproxy cost about 30% more, in the same
time, and kept a requirement that the normal fix broke.

Signs that a normal fix is likely to fail, and that prodproxy is worth it:
- the tests pass but the problem is still there;
- the problem comes back under real traffic, or after a deploy or restart;
- two causes fit the evidence;
- the fix changes concurrency, pools, locks, timeouts, retries, queues or capacity.

## Choosing the bugs to test prodproxy on

The same idea decides which bugs belong in prodproxy's test set. A frontier model that reads code well will spot many
design flaws by reading. If the agent can do that alone, prodproxy adds nothing. The bugs that matter are the ones
where the model's confident fix turns out to be wrong.

So every candidate bug, whether from a real outage ([OUTAGES.md](OUTAGES.md)) or from a real project, goes through a
plain-first filter:

1. **Plain run.** Run Claude Code (Opus 5.5) without prodproxy on the bug several times, blind: no git history, no
   memory carried over (see "Keeping trials blind" in [EXPERIMENTS.md](EXPERIMENTS.md)).
2. **Grade every fix** with a grader that replays production-shaped load, faults or data. A grader that only checks
   that the code compiles, or that the unit tests pass, doesn't count.
3. **Keep the bug only if plain runs fail.** A bug that plain Opus fixes most of the time is a control case. It shows
   that prodproxy doesn't slow the agent down, because the agent should never get past the plain step. A bug where
   plain fixes fail the grader goes into the test set.
4. **Prodproxy run on the kept bugs.** The ticket includes the failed plain fix and its grade, as a developer would
   bring them. This measures what prodproxy is for: fixing what a plain attempt couldn't.

Report both numbers: how often plain fails (how hard the bug is), and how often prodproxy fixes what plain couldn't
(its value). Also report the extra time and tokens.

The with/without runs so far run the arms independently, with the question `off`. Later runs should use the filter
above.

## First candidate from a real project: LSM-DB restart loss

[LSM-DB](https://github.com/ingaleniranjan365/lsmdb) is a small LSM-tree key-value store (Vert.x HTTP API: a
write-ahead log, a memtable, immutable segments, a scheduled merge). It was written for a throughput contest, so
it acknowledges writes early and never syncs its log. That makes it a fair test of how prodproxy does on a project it
has never seen.

**How it breaks.** [examples/lsmdb/dataloss_test.py](../examples/lsmdb/dataloss_test.py) checks three things:
- live reads after concurrent out-of-order writes;
- a clean restart (SIGTERM, what every rolling deploy sends);
- a kill -9 halfway through a second round of writes.

With the defaults (53,000 writes to 5,000 keys, 32 writers):

| Step | Missing | Older than acknowledged |
|---|---|---|
| Read back, no restart | 0 | 0 |
| After a clean restart | 180 | 1,922 |
| After kill -9 | 140 | 100 |

At 25,000 keys (about 263,000 writes per round), a clean restart returned older values for 14,020 keys (56%). The
results are the same on macOS (JDK 24) and Linux (JDK 21), so the bug is deterministic.

**Why it's a good plain-first candidate.** Live traffic looks perfect, and the loss appears only after a restart
following out-of-order writes. Reading the code gives plausible causes, but not a proven one:
- **Recovery shadows newer values.** Recovery rebuilds the memtable from the last 30,000 log records without checking
  the segments. The log is never truncated, so with out-of-order timestamps an older version from the log can hide a
  newer, already flushed one. This probably explains "older than acknowledged". It is a hypothesis, not proven.
- **Unknown cause of missing keys.** The candidates are the merge (it picks versions by position, and segment numbers
  are compared as strings) or a flush cut off by SIGTERM. Unconfirmed.
- **Writes acknowledged before they are written,** and the log never fsynced. This is real, but the clean-restart
  numbers above don't depend on it.

A plain agent is likely to fix the first cause it finds and stop. The grader is the data-loss test itself: zero
missing and zero older keys after both restarts. A fix that only helps the clean restart, or only the crash, fails.

**Memory and disk, for the replica's answers file.** During writes the server held steady at 265–280 MB resident
(70–115 MB heap). After a restart it ran about 380 MB, peaking at 394 MB, because recovery reads 30,000 records and
loads every segment index. No full GCs. The log grew to 378 MB for about 394,000 writes and is never truncated,
while the segments held 42 MB.

**Status:** measured. The first comparison is set up as a competition: plain Claude Code and Claude Code with
prodproxy each get a blind copy and the same short ticket, while the original runs as production with rolling
restarts. A hidden judge then scores both versions on reliability and performance. See
[examples/lsmdb/README.md](../examples/lsmdb/README.md).

**Run 1 (19 Dec), one run per arm** ([results](../examples/lsmdb/results/20261219-run1/README.md)):
- **Data loss:** both arms fixed it completely, with 0 keys lost after a clean restart and after kill -9.
- **Speed:** plain's version was 39% slower (1,285 against 2,104 requests per second, and write p95 47 ms against
  28 ms), though the ticket said "without making it slower" and plain's report claimed it was faster. Its own test
  measured a different workload. prodproxy's version kept the original's speed; it checked with production-shaped
  mixed traffic.
- **Cost:** prodproxy cost 30% more, in the same 31 minutes.

**Run 2 (20 Dec), a repeat** ([results](../examples/lsmdb/results/20261220-run2/README.md)): a tie. Both versions lost
nothing and kept the speed; plain took 14 minutes and prodproxy 28.

**Run 3 (20 Dec), `merge-stale`** ([results](../examples/lsmdb/results/20261220-run3-merge-stale/README.md)): both
fixed the merge completely. Plain's version was the faster one this time, and plain finished in half the time;
prodproxy cost less.

So far LSM-DB doesn't pass the filter: its bugs are visible in the code, and a plain agent finds them. The next
candidates should be bugs whose cause isn't in the code: data only production has, deployment config, or load only
real traffic produces.
