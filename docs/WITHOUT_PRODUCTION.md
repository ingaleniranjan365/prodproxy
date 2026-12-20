# Working without production's observability

Status: built (20 Dec 2026); the stated arm is queued as q009 and q010 ([backlog](../suite/BACKLOG.md)). This page says what prodproxy does when production's signals are
missing or private, and what that costs.

## The two cases

| | What it looks like | What prodproxy does |
|---|---|---|
| **No observability yet** | Logs to stdout, nothing collected, no traces or metrics anywhere | Works from what it's told. The developer states what production looks like (traffic rate, payload sizes, a dependency's latency, what failed and when), and that goes in the answers file in place of measured signals. The replica gets its observability from [otel-attach](https://github.com/ingaleniranjan365/otel-attach), so the agent still sees traces, metrics and logs from the replica. |
| **Observability exists, but the team won't share it** | Privacy, compliance, or simply not wanting a tool connected to production | Two options. (1) Stated facts, as above: nothing is connected. (2) Run prodproxy's readers on the developer's machine, where only shapes come out (counts, percentiles, log templates with ids masked, never row values or raw lines), and share only those. That is how prodproxy already reads production: every read is approved and logged. |

In both cases the loop stays the same: build the replica from the code being changed, replay traffic shaped by
the facts available, reproduce the bug ("before"), fix it, replay "after". What changes is where the shape comes from.

## What it costs

The experiments so far say where prodproxy's advantage came from. In LSM-DB runs 4 and 5 (big-values), both agents
found the cause. The deciding fact was production's frame sizes, up to about 4 KB: whether to store or reject big
frames can't be decided from the code. prodproxy read it from production's request log; plain guessed, once wrong.

Without production's signals, that fact has to come from the developer. If they state it ("frames go up to 4 KB"),
prodproxy keeps the advantage. If nobody knows it, prodproxy is left with a replica and a replay loop on assumed
traffic. That still reproduces and proves a fix under the conditions given, which is more than a unit test does.
But it can't find a trigger nobody described.

So the honest pitch for this mode: prodproxy without production is a reproduce-and-prove harness on the facts you
give it. With production it can also discover the facts.

## How the suite tests it

A third arm, **prodproxy with stated facts only**: the same tools and replica, but the answers file carries only what
the ticket and a developer's short description say, with no production logs or metrics. Comparing it with plain and
full prodproxy separates the two sources of value:
- replica and replay loop alone: stated facts vs plain;
- production's data: full prodproxy vs stated facts.

First candidates: big-values (does it still store the frames without the size distribution?), and the orders case (does
it still reproduce phantom orders without the warehouse's measured latency?).

## How to use it

In the answers file:

```yaml
logs:
  mode: stated
  rate_rps: 100
  latency_ms: {p50: 2, p95: 5}
  payload_bytes: {p50: 330, p99: 3100, max: 4000}   # leave out what you don't know: nothing is invented
  error_rate: 0.0
  symptoms: "a few frames always come back empty right after an OK"
  incidents: ["started after the campaign launch"]
app_logs:
  mode: stated
  notes: ["no errors in the server log when frames go missing"]
replica:
  tracing: {agent: otel-attach}   # a project with no OpenTelemetry: otel-attach attaches it to the replica
```

- CONTEXT.md heads these sections "stated by the developer, not measured".
- `discover_project` drafts this section, with TODOs, when it finds no observability in the repository.
- `tracing.agent: otel-attach` runs otel-attach in host mode on the replica's copy and starts the replica through
  its wrapper. Traces go to prodproxy's trace store (OTLP on 4318), and no code is edited. Override the command with
  `PRODPROXY_OTEL_ATTACH`.
- In the experiment harnesses, `ARMS="plain prodproxy stated"` adds the third arm. Its facts are what a team knows
  without observability: the rate and the symptoms from the ticket. They leave out production's payload sizes (LSM-DB)
  and the warehouse's latency (orders case).
