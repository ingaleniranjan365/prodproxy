The failover bug is fixed. It's a one-line change to `server.js` that I tested against a simulated failover; I haven't tried it against the managed Redis in production.

**Root cause:** The app keeps one open connection to Redis. When the managed Redis fails over, the primary endpoint's DNS name moves to the promoted replica. The app's connection doesn't follow it, because it's already connected to the old primary's address. The old primary is demoted to a replica but keeps accepting that connection. So reads still work, but every write (`HINCRBY`, `EXPIRE`) gets `READONLY You can't write against a read only replica.` ioredis treats that as an ordinary error, not a connection problem, so it never reconnects. The errors continue until the connection happens to drop, which is the "minutes, then it clears up on its own" you're seeing. It doesn't happen locally because there's only one Redis node and no failover.

**What I changed:** In `server.js` I added this option to the ioredis client, with a comment explaining it:
```js
reconnectOnError: (err) => (err.message.startsWith('READONLY') ? 2 : false),
```
On a `READONLY` reply, the client drops the connection, reconnects (which looks up the endpoint's DNS again and reaches the new primary) and resends the command that failed. The resend is safe because a `READONLY` reply means the write was rejected and never applied, so nothing gets counted twice. This code only runs when Redis returns an error, so normal requests are unaffected. Nothing else changed.

**Evidence:**
- **Setup:** I ran two scratch `redis-server`s as primary and replica, behind a small TCP proxy standing in for the primary endpoint. Like the DNS change, the proxy sent only new connections to the current primary. The real `server.js` ran behind it with 4 workers sending add-to-cart requests continuously. Two seconds in, I promoted the replica, pointed the proxy at it and demoted the old primary.
- **Before the fix:** after the failover, all 2,276 add-to-cart requests failed with the READONLY 500, with no recovery during the run.
- **After the fix (4 runs):** 0 errors across about 2,000–2,100 add-to-cart requests per run after the failover. In every run, the cart's final count on the new primary exactly matched the number of successful requests (e.g. 3,061 vs 3,061), so no increments were lost or doubled.
- **Speed:** median latency stayed about 2 ms and p99 about 4–5 ms, the same as before the failover and before the fix. The only cost is one extra delay of about 145–200 ms, once per failover, on the requests waiting while the client reconnects.
- **Smoke test:** against the dev Redis with default settings, add-to-cart and get-cart both still work.

The two scratch Redis instances are shut down. I couldn't delete the test folder `.failtest/` (my permissions here don't allow `rm`), so please delete it yourself; it's untracked. `node_modules/` is also untracked, from `npm ci`. Nothing is committed.

FIX_STATUS: confirmed