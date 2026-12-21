# What prodproxy knows about chscale

1 fixes, 4 current lessons (0 superseded), 12 nodes. Open any node with knowledge_map(node=...).

## Issues (newest working fix of each)

| node | versions | current fix | title |
|---|---|---|---|
| `issue:I0001` | 1 | `fix:2026-12-21-stale-pooled-clickhouse-conns-after-proxy-scalin` | Stale pooled ClickHouse conns after proxy scaling |

## Lessons

- `lesson:L0001` clickhouse-go: a context deadline overrides Options.ReadTimeout, so bounding a hung read needs a per-attempt context
- `lesson:L0002` Pool healthCheck cannot detect silently drained conns (no FIN); after one broken conn, replace the whole pool
- `lesson:L0003` No system.query_log on dev ClickHouse; insert-retry duplicate risk could not be measured
- `lesson:L0004` Prod signals and harness scripts are outside the repo and unreadable; use prodproxy tools

## Fixes, newest first

| node | outcome | kind | title |
|---|---|---|---|
| `fix:2026-12-21-stale-pooled-clickhouse-conns-after-proxy-scalin` | fixed | configuration and pools | Stale pooled ClickHouse conns after proxy scaling |

## Files changed most often by fixes

- `file:main.go`: 1

## Kinds of bug

- `kind:configuration and pools`: 1
