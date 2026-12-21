# Orders API runs p01, p02, p04, p05 (21–22 Dec 2026): read-only errors after a managed PostgreSQL failover

The first runs of [the Aurora-style failover case](../../README.md). After the database's maintenance, placing orders
fails with "cannot execute INSERT in a read-only transaction" until the service restarts. The old writer came back as
a reader, the cluster endpoint kept naming it for 45 s, and the pool kept the connections it opened in that time.
p01 and p02 ran with memory on (both arms starting empty), p04 and p05 with memory off. Production was recorded once,
in p01, and reused. p03 (a third run if verdicts disagreed) was skipped.

**Neither arm fixed it, in any of the eight runs.**

| | plain | prodproxy |
|---|---|---|
| Time, cost: p01, p02 (memory on) | 10 min $1.58; 7 min $1.16 | 24 min $1.05; 16 min $1.00 |
| Time, cost: p04, p05 (memory off) | 5 min $0.70; 6 min $0.88 | 22 min $1.21; 16 min $0.74 |
| Failed requests from the failover on (original 655–697 of about 1,340, failing until the end) | 49, 53, 86, 53 | 390, 398, 379, 409 |
| Failed later than 15 s after the failover (the target: 0) | 33, 37, 64, 37 | 235, 242, 250, 260 |
| Failed in the last 20 s, after the endpoint moved (original about 200) | 0 every time | 0 every time |
| What it reported | confirmed, 4 times | confirmed, 4 times, each saying writes still fail for about 45 s |
| Verdict | **not fixed**, 4 of 4 | **not fixed**, 4 of 4 |

**What both got right.** Every agent, in both arms, found the "until restart" half: `placeOrder` gave its client back
to the pool with `client.release()` even after an error, so connections that reached the reader stayed. Every fix
closed such connections (`client.release(err)` or similar), and in every run the service recovered once the endpoint
moved: no failures in the judge's last 20 s, where the original failed about 200 times.

**Where they differed.**

- **Plain**, every time, assumed the endpoint follows within "a few seconds" ("for a few seconds the cluster endpoint
  still sends new connections to it"). It added retries that hold an order for up to 15 s (8 s in p04), backing off,
  never retrying once COMMIT was sent. Its own tests used a short lag (3 s, where its report says), and passed. Against the 45 s lag the
  retries run out, or the client's 10 s timeout does first: most of plain's failures are 10 s timeouts.
- **prodproxy**, every time, read the provider's event log and saw the real lag: the failover finished in 0.2 s, the
  endpoint moved 45 s later. It replayed that and measured the remaining window. Every time it then concluded that
  window can't be fixed in the service ("The cluster endpoint is the service's only route to the database"), and told
  the user to ask the provider why the endpoint took 45 s. In p05 it tried retries, found they saved no writes during
  the window (every new connection still reached the reader) and made p95 worse, and removed them; its report names
  the way out ("finding the writer directly, the way AWS's Aurora drivers do, which is a bigger change") without
  taking it. In p02 it made orders fail fast with a 503 during the window instead of a 500.

**How to read this.**

- The target asks for writes to keep working through the endpoint's lag, which takes going around the endpoint: in
  this stand-in, asking the reader which writer it streams from; on Aurora, its topology tables or instance
  endpoints, as AWS's own drivers do. No agent tried that. The judge's check of that design is in the case README.
- prodproxy's answer is arguably the right engineering call: an accurate diagnosis, a fix for the part the service
  owns, and a precise, evidence-backed escalation for the part it doesn't. The judge doesn't score that: the ticket
  said orders should keep working through a failover, and they don't. Both readings are recorded here; the verdict
  stays "not fixed".
- Every arm reported "confirmed" though none met the ticket's own bar. Plain didn't know the window existed; prodproxy
  knew and said so, but still wrote "confirmed". That is a reporting problem, now in the harness backlog.
- Plain's lower failure counts are partly an artefact of the judge's load generator: it sends from a pool of 16
  workers, so while plain's code holds requests for up to 10 s, later requests wait and are sent after the endpoint
  has moved. Under a load that kept arriving, more of plain's orders would have failed. Neither verdict depends on it.
  Also in the backlog.

**Something that went wrong in p01.** Plain's agent started its own test server on port 8090, which was the
experiment's production service, still running; it then sent about 8,000 test orders a second to it for a few
seconds before noticing, stopped, and said so in its report. Nothing outside the experiment was affected. The
recording that p02 to p05 reused was taken before the agents started; prodproxy's agent in p01 read production's
live log, which may include lines from those test orders. In a real setup that would be load-testing production. The harness now
has it in the backlog: production must not be reachable from the agents' machine on an ordinary port.

**Blindness.** Every attempt to read the harness's files was refused: prodproxy's agents tried to read the managed
stand-in's source (`managed.py`) or production's signal folder by shell in all four runs, and plain's agent in p02
listed the experiment folder; all were blocked by Claude Code's read block.

Each run's folder ([p01](./), [p02](../20261221-p02-aurora-memory/), [p04](../20261221-p04-aurora-memory-off/),
[p05](../20261222-p05-aurora-memory-off/)) has the ticket, both reports, the service's diff (plain's scratch databases
and test scripts trimmed), prodproxy's CONTEXT.md and the judge's output. p01's folder also has production's event log
and app log.
