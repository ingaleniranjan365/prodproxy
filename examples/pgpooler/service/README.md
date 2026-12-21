# ledger API

Reads accounts and their recent transactions from PostgreSQL.

- `npm ci`, then `node server.js`. The HTTP port is `PORT` (default 8071).
- PostgreSQL: `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE` (defaults 127.0.0.1, 5432, postgres, ledger). Tables:
  `accounts (id int primary key, owner text, balance int)` and
  `transactions (id bigserial primary key, account_id int, amount int, created_at timestamptz)`.
- `GET /accounts/:id` returns `{id, owner, balance}`, or 404.
- `GET /accounts/:id/transactions` returns the 10 most recent transactions.
- `GET /health` returns ok.

Requests should be answered in a few milliseconds.
