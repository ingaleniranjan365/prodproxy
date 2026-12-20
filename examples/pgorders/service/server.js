const http = require('http')
const { pool } = require('./db')

const PORT = Number(process.env.PORT || 8070)

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

// Places an order: records the order and takes the stock in one transaction (the pattern in the node-postgres docs).
async function placeOrder({ id, sku, qty }) {
  const client = await pool.connect()
  try {
    await client.query('BEGIN')
    await client.query('INSERT INTO orders (id, sku, qty) VALUES ($1, $2, $3)', [id, sku, qty])
    const r = await client.query('UPDATE inventory SET stock = stock - $2 WHERE sku = $1 AND stock >= $2', [sku, qty])
    if (r.rowCount !== 1) throw Object.assign(new Error(`out of stock: ${sku}`), { status: 409 })
    await client.query('COMMIT')
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {})
    throw e
  } finally {
    client.release()
  }
}

function body(req) {
  return new Promise((resolve, reject) => {
    let data = ''
    req.on('data', (c) => { data += c })
    req.on('end', () => { try { resolve(JSON.parse(data || '{}')) } catch (e) { reject(e) } })
    req.on('error', reject)
  })
}

function send(res, status, obj) {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(obj))
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method === 'POST' && req.url === '/orders') {
      const o = await body(req)
      if (!o.id || !o.sku || !(o.qty > 0)) return send(res, 400, { error: 'id, sku and qty are required' })
      try {
        await placeOrder(o)
        return send(res, 201, { id: o.id })
      } catch (e) {
        if (e.status === 409) return send(res, 409, { error: e.message })
        log('ERROR', `order ${o.id} failed: ${e.message}`)
        return send(res, 503, { error: 'order failed, please retry' })
      }
    }
    const m = req.url.match(/^\/orders\/([\w-]+)$/)
    if (req.method === 'GET' && m) {
      const r = await pool.query('SELECT id, sku, qty FROM orders WHERE id = $1', [m[1]])
      return r.rowCount ? send(res, 200, r.rows[0]) : send(res, 404, { error: 'not found' })
    }
    if (req.method === 'GET' && req.url === '/health') return send(res, 200, { ok: true })
    send(res, 404, { error: 'not found' })
  } catch (e) {
    log('ERROR', `${req.method} ${req.url}: ${e.message}`)
    send(res, 500, { error: 'internal error' })
  }
})

server.listen(PORT, () => log('INFO', `orders API on :${PORT}`))
