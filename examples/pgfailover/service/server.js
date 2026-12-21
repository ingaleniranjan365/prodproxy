const http = require('http')
const { Pool } = require('pg')

const PORT = Number(process.env.PORT || 8075)

const pool = new Pool({
  host: process.env.PGHOST || '127.0.0.1',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'postgres',
  database: process.env.PGDATABASE || 'orders',
  max: 10,
})
pool.on('error', (err) => log('WARN', `idle database connection error: ${err.message}`))

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

function send(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

function body(req) {
  return new Promise((resolve) => {
    let s = ''
    req.on('data', (c) => (s += c))
    req.on('end', () => {
      try {
        resolve(JSON.parse(s || '{}'))
      } catch {
        resolve({})
      }
    })
  })
}

async function migrate() {
  await pool.query(`CREATE TABLE IF NOT EXISTS orders (
    id bigserial PRIMARY KEY, customer text NOT NULL, amount_cents integer NOT NULL, created_at timestamptz DEFAULT now())`)
  await pool.query(`CREATE TABLE IF NOT EXISTS order_events (
    order_id bigint REFERENCES orders(id), kind text NOT NULL, at timestamptz DEFAULT now())`)
}

// An order and its "placed" event are written in one transaction.
async function placeOrder(customer, amountCents) {
  const client = await pool.connect()
  try {
    await client.query('BEGIN')
    const r = await client.query('INSERT INTO orders (customer, amount_cents) VALUES ($1, $2) RETURNING id', [customer, amountCents])
    await client.query("INSERT INTO order_events (order_id, kind) VALUES ($1, 'placed')", [r.rows[0].id])
    await client.query('COMMIT')
    return r.rows[0].id
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {})
    throw e
  } finally {
    client.release()
  }
}

const server = http.createServer(async (req, res) => {
  if (req.url === '/health') {
    res.writeHead(200)
    return res.end('ok')
  }
  try {
    if (req.method === 'POST' && req.url === '/orders') {
      const b = await body(req)
      const id = await placeOrder(String(b.customer || 'anonymous'), Number(b.amount_cents) || 0)
      return send(res, 200, { id: String(id) })
    }
    const m = req.url.match(/^\/orders\/(\d+)$/)
    if (req.method === 'GET' && m) {
      const r = await pool.query('SELECT id, customer, amount_cents FROM orders WHERE id = $1', [m[1]])
      return r.rows.length ? send(res, 200, r.rows[0]) : send(res, 404, { error: 'not found' })
    }
    res.writeHead(404)
    res.end()
  } catch (e) {
    log('ERROR', `${req.method} ${req.url.replace(/\d+$/, ':id')} failed: ${e.message}`)
    send(res, 500, { error: e.message })
  }
})

migrate()
  .then(() => server.listen(PORT, () => log('INFO', `orders API on ${PORT}`)))
  .catch((e) => {
    log('ERROR', `migration failed: ${e.message}`)
    process.exit(1)
  })
