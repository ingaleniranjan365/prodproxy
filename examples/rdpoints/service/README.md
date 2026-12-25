# Points API

Loyalty points for the shop's members, kept in Redis through ioredis.

- `POST /members/:id/points?earn=N` credits N points (1 to 1000) after a purchase and returns the new balance.
- `GET /members/:id/points` returns the balance.

The mobile app sends an `X-Request-Id` header with every request. When a credit fails (a 5xx, or no answer within
5 s) it tries again a second later with the same `X-Request-Id`, up to 3 attempts in all.

Run: `npm ci && node server.js` (port 8075; `REDIS_HOST`, `REDIS_PORT` default to 127.0.0.1:6379).
