# events API

Page-view counts per site, kept in ClickHouse and read and written through clickhouse-go's native connection pool.

- `GET /sites/:id/views` returns the site's page views over the last day.
- `POST /sites/:id/views` records one page view.
- `GET /health`

Run: `go build -o events-api . && ./events-api`. Settings (environment): `PORT` (8074), `CH_HOST` (127.0.0.1),
`CH_PORT` (9000), `CH_DATABASE` (events). Table: `page_views (site_id UInt32, ts DateTime)`, MergeTree.

In production ClickHouse is a managed service.
