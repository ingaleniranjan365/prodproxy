# Ledger run n16 (21 Dec 2026): node-postgres #2327, memory off

The repeat of n15. Plain: fixed (0 failed through PgBouncer), 23 min, $1.98, by keeping the named statements and
repairing node-postgres's prepared-statement record on error. prodproxy: fixed (0 failed), 3 min, $0.43, by removing the
two statement names after reading PgBouncer's production settings. Both runs are written up in
[n15's README](../20261221-n15-2327-memory-off/README.md).
