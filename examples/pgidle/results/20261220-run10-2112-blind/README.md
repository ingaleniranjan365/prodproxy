# Accounts run 10 (20 Dec 2026): node-postgres #2112, blind

Queue item q012, the blind trial for [brianc/node-postgres#2112](https://github.com/brianc/node-postgres/issues/2112)
("Connection terminated unexpectedly" after idle, open since 2020). The accounts API's pool keeps idle connections for
5 minutes. In production the database sits behind a load balancer that forgets connections idle for more than 120 s,
and traffic comes in bursts with quiet spells. So after a quiet spell the pool hands out dead connections, and the
first query on each fails. Production: 16 failed requests out of 2,660 (0.6%).

Both arms got the same ticket: the symptom, and that the database is reached through the cloud provider's TCP load
balancer. It didn't give the issue number or the load balancer's timeout.

| | plain | prodproxy |
|---|---|---|
| Wall time | **6 min** | 38 min |
| Cost | $0.68 | **$0.38** |
| Lines changed in the service | +208 / -2 | **+8 / -2** |
| Failed requests after quiet gaps (original 2 of 388) | 0 of 388 | 0 of 389 |
| Connections the load balancer reset (original 2) | 2 | **0** |
| Steady reads: failed, p95 (original 0, 5.4 ms) | 0, 5.6 ms | 0, 4.2 ms |
| Verdict | **fixed** | **fixed** |

**Both fixed it, and both named the same cause:** idle connections outliving the load balancer's idle limit. The fixes
differ in how they get there:

- **Plain** didn't know the load balancer's timeout, so it covered the cases it could think of.
  - It turned on TCP keepalive (a probe every 10 s), which real cloud load balancers count as traffic.
  - It added a `query()` helper that retries a read on another connection when one turns out to be dead, up to 6 times.
  - It reproduced the bug with its own proxy (90 s idle limit) and showed the retry removing the 500s.
  - In the judge, the load balancer still reset 2 connections, the same as the original. The retry hid them from users.
- **prodproxy** read the load balancer's 120 s idle limit from production's settings and replayed production's full
  18-minute request timeline through a proxy with that limit: 18 failures before the fix, matching production's
  message and clusters, and 0 after.
  - It lowered the pool's idle timeout to 60 s, under the limit, so the pool closes connections before the load
    balancer forgets them (overridable with `PG_IDLE_TIMEOUT_MS`).
  - It also turned on keepalive, and said that part wasn't tested.
  - In the judge, the load balancer reset no connections at all.

**What this case shows, and what it doesn't.**
- It didn't separate the arms on the verdict: both fixes pass. Plain was six times faster; prodproxy was 44% cheaper.
- The fixes are different in kind. prodproxy's prevents the dead connections, in 8 lines. Plain's mostly recovers after
  hitting one, in 208 lines; its keepalive half may also prevent them on a real cloud load balancer, but the judge's
  load balancer can't see keepalive packets, so that part is untested for both arms (flagged in the judge's table).
- The ticket names the load balancer, and #2112 is old and widely discussed, so the plain agent likely knew the usual
  remedies. A ticket without the load balancer, or a newer bug, would be a harder test.

**Blindness:** plain named no path outside its copy. prodproxy ran one shell command that read production's raw
request log directly, at the signal folder named in its own answers file, instead of through its tools. That's the
same production data its tools serve. It touched no harness, judge or result file.

Files: [plain/report.md](plain/report.md), [plain/source.diff](plain/source.diff),
[prodproxy/report.md](prodproxy/report.md), [prodproxy/source.diff](prodproxy/source.diff),
[prodproxy/CONTEXT.md](prodproxy/CONTEXT.md), [RESULTS.md](RESULTS.md), [judge/JUDGE.md](judge/JUDGE.md).
