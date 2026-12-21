# Ledger API versions, judged

Each version: a fresh database behind PgBouncer with production's settings (transaction pooling, max_prepared_statements = 0); 45 s of mixed reads, 6 at once 20 times a second; then 10 s of reads straight to PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests through PgBouncer | 3260 of 5172 | 0 of 5190 | 0 of 5190 |
| Statements that failed inside PostgreSQL | 2901 | 0 | 0 |
| p95 through PgBouncer | 11.9 ms | 8.3 ms | 8.0 ms |
| Straight to PostgreSQL: failed | 0 of 193 | 0 of 193 | 0 of 193 |
| Still uses named statements | yes | yes | yes |
| Target: no failed requests through PgBouncer | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
