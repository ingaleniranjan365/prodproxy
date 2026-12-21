const http = require('http')
const Redis = require('ioredis')

const PORT = Number(process.env.PORT || 8073)

const redis = new Redis({
  host: process.env.REDIS_HOST || '127.0.0.1',
  port: Number(process.env.REDIS_PORT || 6379),
})
redis.on('error', (err) => log('WARN', `redis connection error: ${err.message}`))

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

function send(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

// Carts live in Redis: one hash per cart (item -> quantity), kept for a day after the last change.
http
  .createServer(async (req, res) => {
    if (req.url === '/health') {
      res.writeHead(200)
      return res.end('ok')
    }
    const m = req.url.match(/^\/carts\/(\w+)(?:\/items\/(\w+))?$/)
    if (!m) {
      res.writeHead(404)
      return res.end()
    }
    const key = `cart:${m[1]}`
    try {
      if (req.method === 'POST' && m[2]) {
        const qty = await redis.hincrby(key, m[2], 1)
        await redis.expire(key, 86400)
        return send(res, 200, { item: m[2], quantity: qty })
      }
      if (req.method === 'GET' && !m[2]) {
        return send(res, 200, await redis.hgetall(key))
      }
      res.writeHead(405)
      res.end()
    } catch (e) {
      log('ERROR', `${req.method} ${m[2] ? '/carts/:id/items/:item' : '/carts/:id'} failed: ${e.message}`)
      send(res, 500, { error: e.message })
    }
  })
  .listen(PORT, () => log('INFO', `cart API on ${PORT}`))
