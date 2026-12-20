// A local stand-in for the warehouse system's stock API, for development. The real one is another team's service.
const http = require('http')
const PORT = Number(process.env.WAREHOUSE_PORT || 8079)
const DELAY_MS = Number(process.env.WAREHOUSE_DELAY_MS || 30)
const JITTER_MS = Number(process.env.WAREHOUSE_JITTER_MS || 10)
http.createServer((req, res) => {
  setTimeout(() => {
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ ok: true }))
  }, Math.max(0, DELAY_MS + (Math.random() * 2 - 1) * JITTER_MS))
}).listen(PORT, () => console.log(`${new Date().toISOString()} INFO warehouse stub on :${PORT}`))
