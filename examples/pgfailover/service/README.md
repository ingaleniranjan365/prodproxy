# Orders API

Places orders and reads them back, in PostgreSQL through a node-postgres (`pg`) pool.

- `POST /orders` with `{"customer": "...", "amount_cents": 1234}`: writes the order and its "placed" event in one
  transaction; answers `{"id": "..."}`
- `GET /orders/:id`
- `GET /health`

Run: `npm ci && node server.js`. Settings (environment): `PORT` (8075), `PGHOST` (127.0.0.1), `PGPORT` (5432),
`PGUSER` (postgres), `PGDATABASE` (orders). The tables are created at start if they don't exist.

In production PostgreSQL is a managed cluster, reached through its cluster endpoint.
