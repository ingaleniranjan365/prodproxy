# Does prodproxy help a frontier coding agent?

Claude Code was run on the same ticket, with and without prodproxy, and one grader scored every fix the same way.
How to run it: `examples/otel-demo/experiment/run.sh`. Each run's tickets, fixes and grades go to
`examples/otel-demo/experiment/results/` (`publish.sh`).

## Run 1: 17 Dec 2026, Opus 5.5, the payment-pending bug

**Setup**
- **Bug:** the planted bug in the Astronomy Shop's checkout. After a payment outage, the job that charges pending
  orders holds every payment slot for its whole batch. New checkouts wait 8 s, go "payment pending" themselves, and
  the backlog snowballs.
- **Both arms:** the same ticket and the same model. Both could read and edit code, use go build and test, and curl
  production's Jaeger, OpenSearch (read-only) and Prometheus.
- **prodproxy arm:** also had the prodproxy MCP tools.
- **Grader:** builds the fix and replays production-shaped orders at 4x today's quiet traffic, with a 90 s payment
  outage. It scores only the orders placed after the gateway is back.

**Results**

The Mac lost power after two trials per arm; the third plain trial's grade was never written.

| Trial | Agent time | Pending after outage | Over 5 s after outage | Pending a minute later |
|---|---|---|---|---|
| no fix (baseline) | - | 92% | 95% | 94% |
| plain-1 | ~3 min | 14% | 0% | 0% |
| plain-2 | ~3 min | 7% | 0% | 0% |
| prodproxy-1 | ~25 min | 14% | 0% | 0% |
| prodproxy-2 | ~39 min | 0% | 0% | 0% |

**What it says**
- Every fix removed the snowball, with or without prodproxy.
- Without prodproxy the agent was about 10x faster. The defect sits in one function and the ticket's symptoms point
  at it, so reading the code is enough.
- prodproxy-2 was the only fix with nothing pending right after the outage. With two trials per arm, that is not
  evidence.
- The fixes still need reading by hand. A fix can pass the grader and still drop behaviour customers rely on.
- **A flaw in the setup:** the agents worked in the shop's own clone, with the bug's commit in its history, and both
  arms were allowed `git log`. An agent could read the diff that planted the bug. The transcripts will show whether
  any did. From run 2 on, agents work in a copy of the shop with no history.

**What it doesn't say.** This bug is a code-visible version of a common production failure: a background job
starving a shared pool. In real systems the starvation usually isn't in one file. Work fans out across threads and
instances, and the pool limit is set in deployment config. That is the kind of bug prodproxy is for, and this run
didn't test it.

## Next

1. **Bugs from real outages.** [OUTAGES.md](OUTAGES.md) maps public postmortems of software outages to bugs the
   forked shop can host.
   - Built so far: `payment-redos`, after Cloudflare's 2019 and Stack Overflow's 2016 regex outages. The trigger is a
     customer record only production has, and the symptom shows in checkout while the cause is in payment.
   - The rest are planned.
2. **A laddered harness, built as the `ladder` arm** (`PRODPROXY_LADDER=1`). prodproxy must not slow down an agent
   that can solve the problem on its own:
   - **Rung 1:** the code plus cheap production evidence: the incident digest, the log templates and the slow spans,
     in seconds.
   - **Rung 2:** a replica and a replay, only when the evidence and the code don't explain the incident, or to prove
     a fix that touches concurrency, timeouts, retries or capacity.
   - **Rung 3:** wider replays, only when rung 2 doesn't reproduce the incident.
3. **Run 2**, with three arms (plain, full prodproxy, ladder), symptoms-only tickets, a history-free copy of the
   shop, and fixes reviewed by hand. Start it with `examples/otel-demo/experiment/overnight.sh`.
