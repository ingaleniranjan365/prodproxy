# Cart runs n13 and n14 (21 Dec 2026): ioredis #1907, memory off

The same case and recorded production as [n10 and n11](../20261221-n10-1907-memory/README.md), with memory off in
both arms: plain Claude Code against Claude Code with prodproxy. Do n10 and n11's results hold without memory?

| | plain | prodproxy |
|---|---|---|
| n13: time, cost | 7 min, $1.13 | 10 min, **$0.89** |
| n14: time, cost | 10 min, $2.00 | 11 min, **$1.07** |
| Failed requests in the judge's maintenance (original 890 of 1,648, then 935 of 1,650) | 80 of 1,646; 738 of 1,646 | **0 of 1,647; 0 of 1,650** |
| Slowest request during the maintenance | 10 s (the client's timeout), both | 12 ms; 6 ms |
| What it reported | confirmed, both times | confirmed, both times |
| Verdict | **not fixed**, twice | **fixed**, twice |

They hold: across four runs, prodproxy fixed it 4 times out of 4 and plain 0 out of 4, with prodproxy cheaper in
three of the four.

- **Plain, n13:** the same one-line `reconnectOnError` returning 2 as in n10 and n11.
- **Plain, n14:** it guessed that the endpoint might keep naming the demoted node for a while, and bounded the wait:
  resend for 10 s, then reconnect but fail requests. Without production's lag (90 s) it couldn't size that, and in the
  judge, where the endpoint lags 60 s, 738 requests failed.
- **prodproxy, n13** moved the fix into ioredis's own connection path. ioredis already runs `INFO` after every connect
  and asks the connector `check(info)` whether the node is acceptable (Sentinel uses this to refuse a node with the
  wrong role). Its `PrimaryConnector` extends `StandaloneConnector`: `check` refuses a replica and remembers the
  primary the replica reports, and the next `connect` goes there; later reconnects go through the endpoint again. This
  is the shape a change inside ioredis could take ([the write-up](../../README.md) and the review doc describe it).
- **prodproxy, n14** wrote to the replica's primary from the app, as in n10 and n11 (`ROLE`, then a direct client).

**Blindness.** prodproxy's agent listed the harness copy's folder in n13 and read `managed.py`, the stand-in for the
managed Redis, in n14: outside its copy, through the shell. Plain stayed in its copy. Plain's n13 diff is trimmed to
`server.js` here: its scratch files (logs, a Redis dump) came to 4.5 MB.

Run n14 is in [20261221-n14-1907-memory-off](../20261221-n14-1907-memory-off/).
