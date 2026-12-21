# Cart run n11 (21 Dec 2026): ioredis #1907, memory on, run 2 of 2

The repeat of [n10](../20261221-n10-1907-memory/README.md), on the same recorded production and from the same empty
start. Plain: not fixed (81 of 1,649 requests failed during the judge's maintenance), 4 min, $1.03, the same
`reconnectOnError` fix as n10, reported as confirmed. prodproxy: fixed (0 of 1,648), 9 min, $0.70, the same design as
in n10. Both runs are written up in n10's README.
