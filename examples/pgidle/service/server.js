const http = require('http')
const { Pool } = require('pg')

const PORT = Number(process.env.PORT || 8071)

// The pool keeps idle connections for a minute. It asks for idle clients to be checked before reuse
// (validateIdleAfterMillis); pg-pool versions without that option ignore it.
const pool = new Pool({
  host: process.env.PGHOST || '127.0.0.1',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'postgres',
  database: process.env.PGDATABASE || 'accounts',
  max: 5,
  idleTimeoutMillis: 60000,
  validateIdleAfterMillis: 1000,
})
pool.on('error', (err) => log('WARN', `idle client error: ${err.message}`))

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

http
  .createServer(async (req, res) => {
    if (req.url === '/health') {
      res.writeHead(200)
      return res.end('ok')
    }
    const m = req.url.match(/^\/accounts\/(\d+)$/)
    if (!m) {
      res.writeHead(404)
      return res.end()
    }
    try {
      const r = await pool.query('SELECT id, balance FROM accounts WHERE id = $1', [Number(m[1])])
      res.writeHead(r.rowCount ? 200 : 404, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(r.rows[0] || {}))
    } catch (e) {
      log('ERROR', `GET /accounts failed: ${e.message}`)
      res.writeHead(500, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ error: e.message }))
    }
  })
  .listen(PORT, () => log('INFO', `accounts API on ${PORT}`))
