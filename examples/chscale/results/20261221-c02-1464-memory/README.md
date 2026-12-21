# Events API run c02 (21 Dec 2026): clickhouse-go #1464, memory on

The repeat of c01, on the same recorded production and from the same empty memory. Plain + memory: not fixed (4 of
978 failed around the scaling events, slowest 10 s), 18 min, $1.24. prodproxy + memory: fixed (0 of 981, slowest
149 ms), 13 min, $0.96. Both runs, what each agent did, and the caveats are written up in
[c01's README](../20261221-c01-1464-memory/README.md).
