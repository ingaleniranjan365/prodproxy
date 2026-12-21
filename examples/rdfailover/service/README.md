# cart API

Shopping carts, kept in Redis.

- `POST /carts/:id/items/:item` adds one of an item to a cart and returns its quantity.
- `GET /carts/:id` returns the cart (item -> quantity).
- `GET /health`

Run: `npm ci && node server.js`. Settings (environment): `PORT` (8073), `REDIS_HOST` (127.0.0.1), `REDIS_PORT` (6379).

In production Redis is a managed service (one primary and one replica, Multi-AZ with automatic failover), reached
through its primary endpoint.
