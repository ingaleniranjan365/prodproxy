const http = require('http')
const Redis = require('ioredis')

const PORT = Number(process.env.PORT || 8075)

// A slow Redis must never hold a request for long: give up on a command after a second.
const redis = new Redis({
  host: process.env.REDIS_HOST || '127.0.0.1',
  port: Number(process.env.REDIS_PORT || 6379),
  commandTimeout: 1000,
})
redis.on('error', (err) => log('WARN', `redis connection error: ${err.message}`))

function log(level, msg) {
  console.log(`${new Date().toISOString()} ${level} ${msg}`)
}

function send(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

// Loyalty points: one counter per member. The mobile app credits points after each purchase and reads the balance.
http
  .createServer(async (req, res) => {
    if (req.url === '/health') {
      res.writeHead(200)
      return res.end('ok')
    }
    const url = new URL(req.url, 'http://x')
    const m = url.pathname.match(/^\/members\/(\w+)\/points$/)
    if (!m) {
      res.writeHead(404)
      return res.end()
    }
    const key = `points:${m[1]}`
    const rid = req.headers['x-request-id'] || '-'
    try {
      if (req.method === 'POST') {
        const points = Number(url.searchParams.get('earn'))
        if (!Number.isInteger(points) || points <= 0 || points > 1000) return send(res, 400, { error: 'earn must be 1..1000' })
        const balance = await redis.incrby(key, points)
        log('INFO', `credited ${points} points to ${m[1]} (request ${rid}); balance ${balance}`)
        return send(res, 200, { member: m[1], balance })
      }
      if (req.method === 'GET') {
        return send(res, 200, { member: m[1], balance: Number((await redis.get(key)) || 0) })
      }
      res.writeHead(405)
      res.end()
    } catch (e) {
      log('ERROR', `${req.method} /members/:id/points failed (request ${rid}): ${e.message}`)
      send(res, 503, { error: e.message })
    }
  })
  .listen(PORT, () => log('INFO', `points API on ${PORT}`))
