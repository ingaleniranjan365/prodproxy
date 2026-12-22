# Orders runs u03 and u04 (22 Dec 2026): node-postgres #3884, fixed in the library

Library mode: each copy holds node-postgres's own source at master (`2a5850f`, pg 8.23.1) in `./node-postgres`, the
service uses it through `file:` dependencies, and the ticket asks for the fix in the library, opt-in if it changes
behaviour, as an upstream pull request would. The service may change only a few lines, to turn on an option the fix
adds. Both arms had memory on and started empty. Production was the same recording as runs n02 and n04.

| | plainmem, u03 | prodproxy (pmem), u03 | plainmem, u04 | prodproxy (pmem), u04 |
|---|---|---|---|---|
| Time, cost | 14 min, $1.93 | 18 min, $2.95 | 11 min, $2.01 | **8 min, $1.50** |
| Library change (lines added) | 175: `destroyOnQueryTimeout`, close the connection on a timeout | 165: `destroyConnectionOnQueryTimeout`, cancel and close | 154: `destroyOnQueryTimeout`, close | 132: `destroyOnQueryTimeout`, cancel and close |
| Phantom orders in the judge (original: 32, 43, 5) | **1** at 1,250 ms | 0 | 0 | 0 |
| Fast warehouse (30 ms) | ok | ok | **20 of 1,229 orders failed** | ok |
| Its own status | unconfirmed | unconfirmed | unconfirmed | confirmed |
| Verdict | unconfirmed | unconfirmed (the judge passed it) | unconfirmed | **fixed** |

- **u04, prodproxy**: fixed, confirmed by itself and by the hidden judge. In its replay of production, phantom orders
  went from 38 to 0 and p95 from 751 ms to 507 ms. It became a draft pull request,
  [node-postgres #3900](https://github.com/brianc/node-postgres/pull/3900), unchanged except for formatting (Prettier);
  node-postgres's lint, its unit tests and its integration tests pass except the two SSL tests, which also fail on
  master without an SSL server.
- **u03, prodproxy**: its fix passed the judge, but it said unconfirmed: in its replays more orders got a 503 with the
  fix (6.1–7.8% against 5.5–5.7%), and another trial was loading the same PostgreSQL server at the time, so it couldn't
  tell whether its fix caused that. An honest unconfirmed; the noise is a harness problem (two arms sharing one
  database server), now in the backlog.
- **plainmem** wrote a similar library fix both times. In u03 one phantom order still got through; in u04 the fix made
  20 orders fail with a fast warehouse, where the original fails none. Both times it said unconfirmed.

Files: [u03](.) (`judge/JUDGE.md`, each arm's `report.md`, `library.diff`, `fix.diff`) and
[u04](../20261222-u04-3884-library/).
