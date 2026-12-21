# Events API: EOF and hung requests while managed ClickHouse scales (clickhouse-go)

Built from reports against ClickHouse's Go client: [clickhouse-go #1464](https://github.com/ClickHouse/clickhouse-go/issues/1464)
("Intermittent EOF Errors", open) and [#1732](https://github.com/ClickHouse/clickhouse-go/issues/1732) (EOF errors while
ClickHouse Cloud's proxy scales down). When the provider's proxy layer is replaced, pooled connections stay open on the
client side with nothing behind them: the next request on one either gets a reset (EOF, "connection reset") or no
answer at all, and hangs until a deadline. New connections work at once. Locally the server is reached directly and
none of this happens.

| File | What it is |
|---|---|
| `service/` | the events API: Go, clickhouse-go v2, the native API with its default pool |
| `scaleproxy.py` | the proxy-layer stand-in: forwards to ClickHouse; a scaling event drains every open connection without closing it (half reset on the next request, half answer nothing); writes the provider's event log |
| `workload.py` | production traffic (60% reads, 40% writes), and prodproxy's replay, which also replays the scaling events from the event log |
| `chscale.answers.yaml` | prodproxy's setup: request log, app log, the provider's event log (`dependency_events`), the proxy stand-in as a replica sidecar |
| `judge.py` | the hidden judge: 20 requests a second with two scaling events; no failed request and none over 3 s |
| `experiment.sh` | plain Claude Code and Claude Code with prodproxy, blind, same ticket, same time; production scales every 120 s |

Needs `go` and `clickhouse` on PATH.

Judge check, run on the Mac on 21 Dec (ClickHouse 27.1, Go 1.24.7, clickhouse-go v2.53.0):

| | original | retry on connection errors, 10 s deadline per try | short deadline per try (0.7 s) + retry |
|---|---|---|---|
| Failed requests around two scaling events | 4 of 976 (3 hung for 10 s, 1 EOF) | 3 of 974 (all hung for 10 s) | 0 of 978 |
| Slowest request | 10,002 ms | 10,003 ms | 791 ms |
| Target | fail | fail | pass |

Only the connections sitting in the pool at the event fail, so the failures are few: "a handful of requests every few
minutes", as the ticket says. A retry alone doesn't help, because a connection that answers nothing holds the request
until its deadline.
