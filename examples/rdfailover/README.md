# Cart API: writes fail with READONLY during managed Redis maintenance (ioredis #1907)

[ioredis #1907](https://github.com/redis/ioredis/issues/1907), open since August 2024: on ElastiCache (cluster mode
off, Multi-AZ, automatic failover), every engine upgrade gives about 10 minutes of `READONLY You can't write against a
read only replica.` The README's `reconnectOnError` for READONLY didn't help, a manual failover from the console
doesn't reproduce it, and nobody in the thread found the cause.

What this case reproduces: during the upgrade the provider fails over, and the old primary stays up as a replica of
the new one. The primary endpoint is a DNS name, and it keeps naming the old node for a while after the failover. A
connection that is already open stays on the old node, so every write gets READONLY; and a reconnect, which is what
`reconnectOnError` does, lands on the old node again until the endpoint follows. On a developer's machine Redis is a
single server and none of this happens.

| File | What it is |
|---|---|
| `service/` | the cart API: Node.js, ioredis 6.2.0, one Redis client with default settings |
| `managed.py` | the managed-Redis stand-in: two redis-servers behind an endpoint that sends new connections to the node it names; a control port runs a failover (promote, demote, move the endpoint LAG seconds later, restart the old primary); writes the provider's event log |
| `workload.py` | production traffic (70% writes), and prodproxy's replay, which also replays production's maintenance from the event log through the stand-in's control port |
| `rdfailover.answers.yaml` | prodproxy's setup: request log, app log, the managed Redis's event log (`dependency_events`), the stand-in as a replica sidecar |
| `judge.py` | the hidden judge: 20 requests a second through a failover whose endpoint follows 60 s late, then a single redis-server |
| `experiment.sh` | plain Claude Code and Claude Code with prodproxy, blind, same ticket, same time; production's endpoint follows 90 s late |

Judge check, run in the workspace on 21 Dec (endpoint lag 30 s):

| | original | `reconnectOnError` returning 2 | following the replica's primary |
|---|---|---|---|
| Failed requests during the maintenance | 629 of 1296 (READONLY) | 33 of 1296 (writes stall until the endpoint follows; the client gives up at 10 s) | 0 of 1296 |
| Target | fail | fail | pass |

`reconnectOnError` returning `true`, as in ioredis's README, reconnects to the endpoint, which still names the
old primary, so writes keep failing until the endpoint follows.

Run: `bash examples/rdfailover/experiment.sh` (needs redis-server: `brew install redis`), or through the suite queue
(items n10 to n12).

## Library mode (scenario `1907-library`)

The runs above fixed the bug in the service's own code. In library mode each copy also holds ioredis's own source at its 6.2.0 release (`./ioredis`, TypeScript, rebuilt with `npm run build`), the service uses
that copy through a `file:` dependency, and the ticket asks for the fix in the library, leaving the service's files
alone, as an upstream pull request would. The judge rebuilds each version's library, and a version that changed the
service's own files fails. Each arm's `library.diff` is the change to the library. A fix the judge confirms becomes
a draft pull request upstream, marked as written entirely by an LLM with prodproxy and reviewed by Niranjan before it
is marked ready. Queue items u01 to u04 ([queue](../../suite/queue.csv)).
