# Events API run c05 (21 Dec 2026): clickhouse-go #1464, memory off

Plain: not fixed (5 of 992 failed, 10 s hangs), 13 min, $0.81. prodproxy: unconfirmed (1 of 990 failed, slowest 2.0 s), 33 min,
$2.26: it chose not to retry inserts that might have reached ClickHouse, after measuring a duplicate. Both runs are
written up in [c04's README](../20261221-c04-1464-memory-off/README.md).
