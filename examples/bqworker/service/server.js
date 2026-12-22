// Sign-ups API and the worker that sends each new user a welcome email.
// POST /signups {"email": "..."} queues a welcome email; the worker in this process sends it through the mail
// provider's HTTP API. GET /health is what the load balancer and the orchestrator probe.
const http = require('http');
const { Queue, Worker } = require('bullmq');

const PORT = Number(process.env.PORT || 8075);
const MAIL_URL = process.env.MAIL_URL || 'http://127.0.0.1:7575';

// One Redis connection config for the whole service.
// Don't queue commands while Redis is unreachable: fail fast instead of piling up requests.
const connection = {
  host: process.env.REDIS_HOST || '127.0.0.1',
  port: Number(process.env.REDIS_PORT || 6379),
  maxRetriesPerRequest: null,
  enableOfflineQueue: false,
};

function log(msg) {
  process.stdout.write(`${new Date().toISOString()} ${msg}\n`);
}

// Repeated errors are logged once a second with a count, so a burst doesn't flood the log.
let last = { msg: '', at: 0, count: 0 };
function logError(where, err) {
  const msg = `${where}: ${err && err.message ? err.message : err}`;
  const now = Date.now();
  if (msg === last.msg && now - last.at < 1000) {
    last.count++;
    return;
  }
  if (last.count) log(`ERROR ${last.msg} (repeated ${last.count} more times)`);
  log(`ERROR ${msg}`);
  last = { msg, at: now, count: 0 };
}

const queue = new Queue('welcome-emails', { connection });
queue.on('error', (err) => logError('queue', err));

async function sendWelcome(email, jobId) {
  const res = await fetch(`${MAIL_URL}/send`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ to: email, template: 'welcome', ref: jobId }),
    signal: AbortSignal.timeout(10_000),
  });
  if (!res.ok) throw new Error(`mail provider answered ${res.status}`);
  return (await res.json()).id;
}

const worker = new Worker(
  'welcome-emails',
  async (job) => {
    const id = await sendWelcome(job.data.email, job.id);
    return { messageId: id };
  },
  { connection, concurrency: 2 },
);
worker.on('error', (err) => logError('worker', err));
worker.on('failed', (job, err) => logError(`job ${job && job.id}`, err));

function json(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
}

const server = http.createServer((req, res) => {
  if (req.method === 'GET' && req.url === '/health') return json(res, 200, { ok: true });
  if (req.method === 'POST' && req.url === '/signups') {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', async () => {
      let email;
      try {
        email = JSON.parse(body || '{}').email;
      } catch {
        return json(res, 400, { error: 'invalid JSON' });
      }
      if (!email || !/^[^@\s]+@[^@\s]+$/.test(email)) return json(res, 400, { error: 'email required' });
      try {
        const job = await queue.add('welcome', { email }, { removeOnComplete: 1000, removeOnFail: 5000 });
        log(`signup ${email} queued as job ${job.id}`);
        json(res, 202, { queued: job.id });
      } catch (err) {
        logError('signup', err);
        json(res, 503, { error: err.message });
      }
    });
    return;
  }
  json(res, 404, { error: 'not found' });
});

server.listen(PORT, () => log(`listening on ${PORT}, Redis ${connection.host}:${connection.port}`));

async function shutdown() {
  server.close();
  await worker.close().catch(() => {});
  await queue.close().catch(() => {});
  process.exit(0);
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
