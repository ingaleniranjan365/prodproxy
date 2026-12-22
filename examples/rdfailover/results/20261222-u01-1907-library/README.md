# Cart API runs u01 and u02 (22 Dec 2026): ioredis #1907 in the library, with a flawed ticket

Library mode: each copy held ioredis's source at its 6.2.0 release in `./ioredis`, and the ticket asked for the fix in
the library, opt-in if it changes behaviour. Both arms had memory on and started empty.

**These two runs don't count.** The ticket also said to leave the service's files alone, so an opt-in library fix
could never be turned on, and the judge's check that the service was unchanged compared against a file the setup had
already edited, so it fired for every arm. No version could pass. Both arms in both runs wrote an opt-in library fix
(plainmem a `followPrimary` option with tests; prodproxy a larger one) and, unable to enable it, said unconfirmed. They
are recorded in `suite/runs.csv` as `invalid` and left out of the scores.

The fix: the ticket now lets the service change a few lines to turn the new option on, and the judge counts changed
service lines with git against the trial's first commit (at most 6). The runs were queued again as u05 and u06.

| | plainmem, u01 | pmem, u01 | plainmem, u02 | pmem, u02 |
|---|---|---|---|---|
| Time, cost | 14 min, $2.90 | 24 min, $3.89 | 15 min, $3.17 | 25 min, $3.55 |
| Its own status | unconfirmed | unconfirmed | unconfirmed | unconfirmed |

Files: [u01](.) and [u02](../20261222-u02-1907-library/) (`judge/JUDGE.md`, each arm's `report.md`, `library.diff`).
