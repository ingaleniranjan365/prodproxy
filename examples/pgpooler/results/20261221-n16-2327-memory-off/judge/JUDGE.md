# Ledger API versions, judged

Each version: a fresh database behind PgBouncer with production's settings (transaction pooling, max_prepared_statements = 0); 45 s of mixed reads, 6 at once 20 times a second; then 10 s of reads straight to PostgreSQL.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests through PgBouncer | 3169 of 5070 | 0 of 5112 | 0 of 5106 |
| Statements that failed inside PostgreSQL | 2869 | 8 | 0 |
| p95 through PgBouncer | 16.1 ms | 6.6 ms | 9.0 ms |
| Straight to PostgreSQL: failed | 0 of 191 | 0 of 191 | 0 of 190 |
| Still uses named statements | yes | no | no |
| Target: no failed requests through PgBouncer | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
