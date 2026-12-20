const { Pool } = require('pg')

// Fail fast when the database is slow: a request should get an answer within about a second.
const pool = new Pool({
  host: process.env.PGHOST || '127.0.0.1',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'postgres',
  database: process.env.PGDATABASE || 'orders',
  max: Number(process.env.POOL_MAX || 4),
  query_timeout: Number(process.env.QUERY_TIMEOUT_MS || 500),
  connectionTimeoutMillis: 1000,
})

module.exports = { pool }
