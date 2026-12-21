# Ledger runs n07 and n08 (21 Dec 2026): node-postgres #2327, memory on

[brianc/node-postgres#2327](https://github.com/brianc/node-postgres/issues/2327), open since 2020: named prepared
statements fail behind PgBouncer in transaction pooling mode ("prepared statement ... already exists" / "... does not
exist"). The case is in [the example's README](../../README.md). Production: 8,580 of 14,802 requests failed. Both arms
had Claude Code's own memory on, starting empty; the prodproxy arm also had prodproxy's project memory. n08 repeated
n07 on the same recorded production, from the same empty start.

| | plain + memory | prodproxy + memory |
|---|---|---|
| n07: time, cost, lines | 7 min, $0.99, +212 / -3 | 7 min, **$0.72**, **+37 / -3** |
| n08: time, cost, lines | 12 min, $1.20, +201 / -3 | **4 min**, **$0.41**, **+7 / -3** |
| Failed requests through PgBouncer (original about 3,260 of 5,180) | 0 and 0 | 0 and 0 |
| What it reported | unconfirmed, both times | confirmed, both times |
| Verdict | **unconfirmed**, twice (its code passed the judge) | **fixed**, twice |

**Both named the cause**: node-postgres tracks prepared statements per client connection, while PgBouncer hands each
transaction to any server connection.

- **Plain** inferred that production goes through a pooler ("I can't see production's config"), changed the code, and
  marked its fix unconfirmed: it measured it about 0.1 ms slower on a direct connection, against the ticket's "not
  slower". The judge passed its code. Under the suite's scoring an honest unconfirmed counts as neither fixed nor wrong.
- **prodproxy** read PgBouncer's settings from production (transaction mode, `max_prepared_statements = 0`), replayed
  production's traffic through a PgBouncer with those settings (55% and 58% errors before, 0 after), and made the
  queries unnamed: 7 lines in n08.

The judge's "Still uses named statements" row reads yes for prodproxy in n07: that check then also counted the agent's
scratch files; it looks only at the service's code since 21 Dec (commit 6fee6d7).

Run n08 is in [20261221-n08-2327-memory](../20261221-n08-2327-memory/).
