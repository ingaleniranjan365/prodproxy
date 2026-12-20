# accounts API

Reads account balances from PostgreSQL.

- `npm ci`, then `node server.js`. The HTTP port is `PORT` (default 8071).
- PostgreSQL: `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE` (defaults 127.0.0.1, 5432, postgres, accounts). The table is
  `accounts (id int primary key, balance int)`.
- `GET /accounts/:id` returns `{id, balance}`, or 404. `GET /health` returns ok.

Requests should be answered in a few milliseconds.
