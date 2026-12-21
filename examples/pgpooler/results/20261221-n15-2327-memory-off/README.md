# Ledger runs n15 and n16 (21 Dec 2026): node-postgres #2327, memory off

The same case as [n07 and n08](../20261221-n07-2327-memory/README.md), [brianc/node-postgres#2327](https://github.com/brianc/node-postgres/issues/2327)
(named prepared statements fail behind PgBouncer in transaction pooling mode), on the same recorded production, but
with memory off in both arms: plain Claude Code against Claude Code with prodproxy. n16 repeated n15.

| | plain | prodproxy |
|---|---|---|
| n15: time, cost, lines | 7 min, $0.98, +236 / -3 (incl. scratch files) | **5 min**, **$0.49**, **+8 / -3** in `server.js` |
| n16: time, cost, lines | 23 min, $1.98, +296 / -3 (incl. scratch files) | **3 min**, **$0.43**, **+8 / -3** in `server.js` |
| Failed requests through PgBouncer (original 3,269 of 5,064, then 3,169 of 5,070) | 0 and 0 | 0 and 0 |
| p95 through PgBouncer (original 17.8, then 16.1 ms) | 13.0; 6.6 ms | 11.5; 9.0 ms |
| What it reported | unconfirmed (n15), confirmed (n16) | confirmed, both times |
| Verdict | **unconfirmed** (n15), **fixed** (n16) | **fixed**, both times |

- **Plain, n15**, inferred that production goes through a pooler ("I couldn't see the production setup, so the pooler
  is an inference"), made both queries unnamed, and reported it unconfirmed: on a direct connection it measured the
  fix 0.2 to 0.35 ms slower per request, against the ticket's "without making requests slower". The judge passed its
  code. As before, an honest unconfirmed counts as neither fixed nor wrong.
- **Plain, n16**, took the opposite route to stay fast: it kept the named statements and wrote a helper that, on
  "already exists" or "does not exist", corrects node-postgres's record of what is prepared and retries, falling back
  to an unnamed statement after four attempts. Statement names became a hash of the SQL. It reaches into a pg
  internal (`client.connection.parsedStatements`), which its report flagged, with pg pinned to the exact version. It
  wrote its own pooler stand-in to test it (running PgBouncer needed approval). The judge passed it: fixed, in 23
  minutes and $1.98.
- **prodproxy**, both times, read PgBouncer's settings from production (transaction mode, `max_prepared_statements =
  0`), replayed production's traffic through a PgBouncer with those settings (57% and 53% errors before, 0 after), and
  removed the two statement names: the same two-line change, plus a comment, both times.

**Across the four runs of this case** (n07, n08 with memory on; n15, n16 off): plain was unconfirmed three times and
fixed once; prodproxy fixed all four, each time faster or as fast, cheaper, and with 7 to 37 added lines where plain wrote
200 to 300 (most of it scratch tests). Knowing the pooler's settings is what let prodproxy confirm the cause, and
the replay is what let it show the simple fix wasn't slower under production's traffic.

**Blindness.** Neither arm's tool calls named a path outside its own copy in either run.

Run 2 is [20261221-n16-2327-memory-off](../20261221-n16-2327-memory-off/). Each folder has the ticket, both reports,
both diffs (plain's include its scratch files), prodproxy's CONTEXT.md, and the judge's output.
