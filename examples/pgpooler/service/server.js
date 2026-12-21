const http = require('http')
const { Pool } = require('pg')

const PORT = Number(process.env.PORT || 8071)

const pool = new Pool({
  host: process.env.PGHOST || '127.0.0.1',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'postgres',
  database: process.env.PGDATABASE || 'ledger',
  max: 10,
})
pool.on('error', (err) => log('WARN', `idle client error: ${err.message}`))

// The hot queries are named, so each connection parses and plans them once and then reuses the plan.
const ACCOUNT = 'SELECT id, owner, balance FROM accounts WHERE id = $1'
const RECENT = 'SELECT id, amount, created_at FROM transactions WHERE account_id = $1 ORDER BY created_at DESC LIMIT 10'

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

function send(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

http
  .createServer(async (req, res) => {
    if (req.url === '/health') {
      res.writeHead(200)
      return res.end('ok')
    }
    const m = req.url.match(/^\/accounts\/(\d+)(\/transactions)?$/)
    if (!m) {
      res.writeHead(404)
      return res.end()
    }
    const id = Number(m[1])
    try {
      if (m[2]) {
        const r = await pool.query({ name: 'recent_transactions', text: RECENT, values: [id] })
        return send(res, 200, r.rows)
      }
      const r = await pool.query({ name: 'account_by_id', text: ACCOUNT, values: [id] })
      send(res, r.rowCount ? 200 : 404, r.rows[0] || {})
    } catch (e) {
      log('ERROR', `GET ${m[2] ? '/accounts/:id/transactions' : '/accounts/:id'} failed: ${e.message}`)
      send(res, 500, { error: e.message })
    }
  })
  .listen(PORT, () => log('INFO', `ledger API on ${PORT}`))
