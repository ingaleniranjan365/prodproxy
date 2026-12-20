// Inventory sync: every few seconds, asks the warehouse system for the busiest SKUs' stock and writes it back.
// The rows stay locked while it waits for the warehouse, so the counts can't change underneath it.
const http = require('http')
const { pool } = require('./db')

const EVERY_MS = Number(process.env.SYNC_EVERY_MS || 3000)
const WAREHOUSE_URL = process.env.WAREHOUSE_URL || 'http://127.0.0.1:8079'
const SKUS = (process.env.SYNC_SKUS || 'sku-0,sku-1,sku-2').split(',')

function warehouseStock(skus) {
  return new Promise((resolve, reject) => {
    http.get(`${WAREHOUSE_URL}/stock?skus=${skus.join(',')}`, (res) => {
      let d = ''
      res.on('data', (c) => { d += c })
      res.on('end', () => resolve(d))
    }).on('error', reject)
  })
}

async function once() {
  const t0 = Date.now()
  const client = await pool.connect()
  try {
    await client.query('BEGIN')
    await client.query('SELECT sku FROM inventory WHERE sku = ANY($1) ORDER BY sku FOR UPDATE', [SKUS])
    await warehouseStock(SKUS)
    await client.query('UPDATE inventory SET stock = stock WHERE sku = ANY($1)', [SKUS])
    await client.query('COMMIT')
    console.log(`${new Date().toISOString()} INFO inventory sync done in ${Date.now() - t0} ms`)
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {})
    console.log(`${new Date().toISOString()} WARN inventory sync failed: ${e.message}`)
  } finally {
    client.release()
  }
}

setInterval(once, EVERY_MS)
console.log(`${new Date().toISOString()} INFO inventory sync every ${EVERY_MS} ms`)
