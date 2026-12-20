# Orders API

A small orders API on PostgreSQL (Node.js, `pg`).

- `POST /orders` `{"id", "sku", "qty"}`: records the order and takes the stock, in one transaction. 201 on success,
  409 when out of stock, 503 when the database is too slow (the client should retry).
- `GET /orders/<id>`: the order, or 404.
- `sync.js`: the inventory sync, every 3 s, against the warehouse system's stock API.
- `warehouse.js`: a local stand-in for the warehouse API, for development.

Requests must fail fast when the database is slow: callers get an answer within about a second.

```
createdb orders && psql -d orders -f schema.sql
npm ci
node warehouse.js & node sync.js & node server.js     # PG* environment variables select the database
```
