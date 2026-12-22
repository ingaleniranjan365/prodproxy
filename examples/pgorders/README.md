# Orders API: phantom orders from a query timeout (node-postgres #3884)

A test case built from an open node-postgres bug ([#3884](https://github.com/brianc/node-postgres/issues/3884)). The
service, in [`service/`](service/README.md), is a small orders API on PostgreSQL that follows the transaction pattern
in node-postgres's documentation: BEGIN, the work, COMMIT; ROLLBACK on error; release the client in `finally`. Its
pool sets `query_timeout: 500`, so requests fail fast.

**The bug.** When a statement is still running after the timeout, node-postgres queues the ROLLBACK behind it; the
ROLLBACK times out too and is never sent. `release()` hands the client back to the pool still inside the open
transaction, and the next request's COMMIT commits the failed order. The customer was told the order failed (503,
"please retry"), and the order is in the table and gets shipped.

**The trigger is outside the code.** The inventory sync locks the three busiest SKUs while it waits for the warehouse
system's stock API. Locally the warehouse answers in about 30 ms and nothing goes wrong. In production it takes about
1.25 s, so orders for those SKUs wait on the lock past the timeout. Only production's signals show that: the sync's own
log lines ("inventory sync done in 1263 ms"), timeouts in the server log, and phantom orders found by the nightly
reconciliation.

**A tempting fix** is to raise `query_timeout`. It hides the bug at 1.25 s, but phantoms come back when the warehouse is
slower, and requests stop failing fast.

## Validation

[`judge.py`](judge.py) runs each version against warehouse delays of 30, 1,250, 2,500 and 4,000 ms. A version passes
when no order answered 503 is in the table at any delay. It must also keep passing the other checks: it installs
and starts, no order answered 201 is missing, and requests still fail fast. Validated on 20 Dec 2026, 25 s per delay
([full results](validation/JUDGE.md)):

| | original | reference fix | timeout raised to 1.5 s | timeout raised to 3 s |
|---|---|---|---|---|
| Phantom orders at 1,250 / 2,500 / 4,000 ms | 20 / 25 / 2 | **0 / 0 / 0** | 0 / 0 / 17 | 0 / 0 / 3 |
| Fail fast at every delay | yes | yes | no | no |
| Verdict | fails (as it must) | **fixed** | not fixed | not fixed |

The reference fix ([diff](validation/reference-fix.diff)) passes the error to `release()`, so a client whose
transaction failed is closed instead of reused. The tempting fix is in [this diff](validation/tempting-fix-timeout-1500.diff).

## Running it

```
bash examples/pgorders/experiment.sh                  # one run, in the background, about 1.5 hours
tail -f .prodproxy/pgorders-experiments/latest/run.log
```

The suite's queue runs it as item q008. [`experiment.sh`](experiment.sh) follows the LSM-DB harness:
1. **Blind copies** of [`service/`](service/README.md), each with its own ports and database.
2. **Production:** the original, with a warehouse that answers in 1.25 s and 40 orders a second. It writes a request
   log, where reconciliation marks phantom orders, and the server's log. Production is recorded after warm-up, and
   later runs can reuse the recording with `SIGNALS_FROM`.
3. **The two blind arms**, with the same ticket.
4. **The judge and verdicts.**

prodproxy's view of the service is [`pgorders.answers.yaml`](pgorders.answers.yaml). Its replica runs the warehouse
stub at production's measured latency, the way prodproxy replays a dependency's behaviour; here the latency comes from
the answers file rather than from traces.

**PostgreSQL** comes from what the machine already has, so nothing is downloaded: the Astronomy Shop's image
(`postgres:19.0`) in Podman or Docker, else a native PostgreSQL, else the run stops at once and says what to install.

Checked on 20 Dec 2026 with a stand-in agent, end to end:
- Production produced 31 phantom orders during a 40 s warm-up.
- The judge scored three versions, and the verdicts were written.
- prodproxy's replica, built and started from the answers file, failed 5% of orders under production's warehouse
  latency, against 4.8% in production.

Files: [`workload.py`](workload.py) (production traffic, prodproxy's replay, the judge's runs; reconciliation finds
phantom orders), [`judge.py`](judge.py), [`validation/`](validation/JUDGE.md) ([raw results](validation/judge.json)); the service's
[`package.json`](service/package.json) and [`package-lock.json`](service/package-lock.json) pin `pg` 8.16.3, which has the bug.

## Library mode (scenario `phantom-library`)

The runs above fixed the bug in the service's own code. In library mode each copy also holds node-postgres's own source at master `2a5850f` (`./node-postgres`; the service uses its `pg` and `pg-pool`), the service uses
that copy through a `file:` dependency, and the ticket asks for the fix in the library, leaving the service's files
alone, as an upstream pull request would. The judge rebuilds each version's library, and a version that changed the
service's own files fails. Each arm's `library.diff` is the change to the library. A fix the judge confirms becomes
a draft pull request upstream, marked as written entirely by an LLM with prodproxy and reviewed by Niranjan before it
is marked ready. Queue items u01 to u04 ([queue](../../suite/queue.csv)).
