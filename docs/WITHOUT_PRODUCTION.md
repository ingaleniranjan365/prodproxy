# Working without production's observability

Status: planned ([backlog](../suite/BACKLOG.md)). This page says what prodproxy does when production's signals are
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

## What it needs

- An answers-file mode for stated facts: `logs: {mode: stated, rate_rps, payload_bytes: {p50, p99, max}, error_rate,
  incidents: [...]}`. `metrics: {mode: manual}` exists already. CONTEXT.md marks stated facts as stated, not measured.
- `discover_project` asks for those facts when it finds no observability, instead of stopping.
- otel-attach run on the replica when the project has no OpenTelemetry: its wrapper starts the service with
  OpenTelemetry attached, and prodproxy's trace store receives the spans.
- The third arm in the experiment harnesses (`ARMS="plain prodproxy stated"`).
