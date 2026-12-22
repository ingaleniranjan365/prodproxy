# Sign-ups API

`POST /signups` with `{"email": "..."}` queues a welcome email (BullMQ on Redis); the worker in the same process sends
it through the mail provider's HTTP API (`MAIL_URL`). `GET /health` is what the load balancer and the orchestrator
probe.

```bash
npm ci
REDIS_HOST=127.0.0.1 REDIS_PORT=6379 MAIL_URL=http://127.0.0.1:7575 node server.js   # PORT defaults to 8075
```

In production: Node.js 22, Redis is a managed Redis (primary endpoint), and the mail provider is an external HTTP API.
