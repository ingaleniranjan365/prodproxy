I found the cause, fixed it in `server.js`, and reproduced both the bug and the fix locally.

**Root cause:** In production you reach Redis through the "primary endpoint", a DNS name. During maintenance the managed service fails over: the replica is promoted and the old primary becomes a read-only replica. The DNS name moves, but connections already open stay on the old node. ioredis keeps one long-lived connection, and the demoted node doesn't close it; it just rejects every write with `READONLY`. ioredis doesn't reconnect on error replies by default, so every add-to-cart returns a 500 until that connection happens to drop, which is why it lasts minutes and then clears on its own. Locally there's a single Redis that never changes role, so it never happens.

**What I changed:** one option on the Redis client in `server.js`, with a comment explaining it:
```js
reconnectOnError: (err) => (err.message.startsWith('READONLY') ? 2 : false),
```
When a write comes back `READONLY`, ioredis now drops the connection and reconnects, which looks up the DNS name again and reaches the new primary. The `2` tells it to resend the failed command. That's safe because a replica rejects a `READONLY` write without running it, so nothing is counted twice. Nothing else changed: `package.json` and `node_modules` are untouched.

**Evidence:** I ran two local Redis servers (primary and replica) behind a small proxy that acts like the primary endpoint: new connections go to the current primary, existing ones stay where they are. I sent continuous add-to-cart requests and triggered a failover partway through:
- **Original code:** every write failed with `READONLY` and kept failing after the endpoint pointed at the new primary (80,547 errors in one run). It also failed with Redis's coordinated `FAILOVER` command (37,216 errors), which pauses writes until the replica catches up, the way a planned maintenance failover does.
- **Fixed code, coordinated failover:** 0 errors in each run, at endpoint lags of 0 s and 3 s. Successful responses matched the stored totals exactly (72,340 = 72,340 and 46,797 = 46,797), so no increments were lost or doubled, and the 24-hour expiry was still set.
- **One run that didn't balance:** in an earlier run, my test script promoted the new node before demoting the old one. That lost 58 of 73,410 increments: the old primary briefly accepted writes that never replicated. That's a flaw in how the test failed over, not the client, and it went away with the coordinated failover.
- **Speed:** normal requests are no slower. The new option only runs when Redis returns an error, and median latency with no failover was 1.7–2.1 ms for both versions. Requests that arrive during the failover itself, while DNS still points at the old node, now wait and then succeed instead of failing. With a 3 s lag the slowest took about 4 s.
- **Dev Redis:** the app still works against it with default settings (add and read a cart).

**Things you should know:**
- During a failover, ioredis logs a `MaxListenersExceededWarning` from its own reconnect code. I checked the ioredis code: the extra listeners are released when the old connection closes, so it's noise, not a leak.
- Two things are left in the folder. `.scratch/` holds my test proxy and scripts; deleting it needed your approval, so please remove it yourself. `npm ci` created `node_modules/`, and since there's no `.gitignore` it shows as untracked. The two test Redis servers are shut down, and the dev Redis is untouched.

FIX_STATUS: confirmed