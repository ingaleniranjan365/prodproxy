# Working without production's observability

Status: stated facts built 20 Dec 2026; local evidence built 23 Dec 2026. This page says what prodproxy does when
production's signals are missing or private, and what that costs.

## The three cases

| | What it looks like | What prodproxy does |
|---|---|---|
| **Nothing at all** | No observability, no staging, nobody to ask (an open-source issue, a new project, an unattended run) | **Local evidence, automatically.** `start_task` finds no signals in the repository and drafts the answers file itself, with no questions: [otel-attach](https://github.com/ingaleniranjan365/otel-attach) detects the service, how it's started and its port. The agent writes a scenario from the issue, and prodproxy runs it against the service with OpenTelemetry attached, before and after the fix. Details below. |
| **No observability, but someone knows production** | Logs to stdout, nothing collected | **Stated facts.** The developer states what production looks like (traffic rate, payload sizes, a dependency's latency, what failed and when), and that goes in the answers file in place of measured signals. The replica gets traces from otel-attach as above. |
| **Observability exists, but the team won't share it** | Privacy, compliance, or not wanting a tool connected to production | Two options. (1) Stated facts: nothing is connected. (2) Run prodproxy's readers on the developer's machine, where only shapes come out (counts, percentiles, log templates with ids masked, never row values or raw lines), and share only those. That is how prodproxy already reads production: every read is approved and logged. |

In every case the loop stays the same: run the service from the code being changed, send it traffic shaped by the
facts available, reproduce the bug ("before"), fix it, run it again ("after"). What changes is where the shape comes
from, and the label on the result.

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

## Local evidence

**By default, prodproxy now advises skipping itself here.** When a repository has no production or staging signals,
the MCP server tells the agent at startup, before any tool call, to fix the bug the normal way. `start_task` says the
same, with its reasons (`fit`). The developer can still ask for prodproxy, and then everything below applies.

**Why:** on 24 SWE-rebench tasks, prodproxy working from local evidence fixed no more bugs than a plain agent. Of
those, 12 were chosen because their flow crosses several components. It cost 1.1 to 3.5 times as much on every
task. The two tasks it won and the two it lost had nothing in their wording that told them apart, so the rule rests on
what the repository has, not on keywords. `PRODPROXY_SKIP_ADVICE=off` turns the advice off (the experiments use it).

What happens, step by step, when the developer does ask:

1. **`start_task` drafts the setup.** With no answers file and no observability in the repository (no Jaeger,
   OpenSearch, Elasticsearch, Loki, Prometheus or Collector configured), it runs `otel-attach detect` and writes
   `.prodproxy/answers.yaml` with `mode: local`: the service, its start command and port, and tracing by otel-attach.
   A library, CLI or compiler with no long-running service gets `replica.kind: none`. Every guess is listed at the top
   of the file; the agent can correct the start command or add a build step.
2. **The agent writes `.prodproxy/scenario.yaml` from the issue**: what reproduces it.

   ```yaml
   requests:                 # sent to the running service, `repeat` times each, `concurrency` at a time
     - method: POST
       path: /api/orders
       json: {"sku": "A1", "qty": 2}
       expect_status: 201    # a number or a list; default: any 2xx
       expect_contains: '"status":"created"'
       expect_not_contains: error
   repeat: 10
   concurrency: 4
   commands:                 # run in the project once per replay, with OpenTelemetry where the language allows
     - run: pytest tests/test_orders.py -k duplicate
       expect_exit: 0
       timeout_s: 600
   ```

   A scenario that passes before the fix doesn't reproduce the issue; the agent changes it until "before" fails.
3. **`start_replica`, `replay_load("before")`, `replica_traces`, `replica_logs`**: the service runs with
   OpenTelemetry attached, the scenario runs against it, and the agent reads which requests or commands failed, the
   traces and the log lines with trace ids.
4. **Fix, `start_replica` again, `replay_load("after")`, `compare_with_production`.** The comparison shows "before"
   and "after" side by side, with "production: none, local evidence" where production's numbers would be.

**Tracing without touching the project:**

| Language | How |
|---|---|
| Java, Kotlin | The OpenTelemetry Java agent, through otel-attach's `run-with-otel.sh` |
| Python | `opentelemetry-distro` and the instrumentations for the libraries the project has, installed in `~/.cache/prodproxy/otel` (`PRODPROXY_CACHE`), loaded through `sitecustomize` after the project's own packages. If the project already has `opentelemetry-api`, the SDK installed is the release that matches it |
| Node, TypeScript | `@opentelemetry/auto-instrumentations-node` from the same cache, through `NODE_OPTIONS=--require` |
| Go, .NET, Rust, others | An OpenTelemetry SDK already in the code exports to prodproxy's trace store; without one, the run is untraced, and requests and commands are still judged |

If an install fails (no network, no pip or npm), the command runs untraced and the result says so: tracing never
breaks the run it observes. Nothing is installed into the project, its `node_modules`, `package.json` or its Python
environment.

**Settings:** `PRODPROXY_LOCAL=off` turns the fallback off (start_task asks for `discover_project` first, as before);
`PRODPROXY_OTEL_ATTACH` overrides the otel-attach command (default: the latest otel-attach from GitHub through uvx);
`PRODPROXY_CACHE` moves the cache.

**What it can't do:** find a trigger nobody described. Local evidence proves a fix under the scenario the agent wrote
from the issue; if the issue leaves out the conditions (a payload size, a dependency's latency), so does the proof.
Connecting production's signals, or stating the facts, is what closes that gap.

## How the suite tests it

**Local evidence:** the [SWE-rebench control](../suite/SWEREBENCH.md). Its tasks are real issues from July 2026 with no
production behind them, so the prodproxy arm runs entirely on local evidence. Runs where prodproxy is never called
are left out of the score.

**Results:**
- On the first, unselected tasks: plain 6 fixed, prodproxy 5.
- On 12 tasks chosen for flows across components: 8 each.
- prodproxy cost more on all of them.

Hence the default above. A further arm, `available`, installs prodproxy with no instruction to use it. It checks that
the agent skips prodproxy on its own and costs about what plain does.

**Stated facts:**

A third arm, **prodproxy with stated facts only**: the same tools and replica, but the answers file carries only what
the ticket and a developer's short description say, with no production logs or metrics. Comparing it with plain and
full prodproxy separates the two sources of value:
- replica and replay loop alone: stated facts vs plain;
- production's data: full prodproxy vs stated facts.

First candidates: big-values (does it still store the frames without the size distribution?), and the orders case (does
it still reproduce phantom orders without the warehouse's measured latency?).

## How to state the facts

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
