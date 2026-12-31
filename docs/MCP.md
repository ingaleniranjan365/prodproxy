# prodproxy as an MCP server

Your coding agent (VS Code, Claude Code, Cursor) runs the loop and edits the code. prodproxy gives it a production-like
sandbox through MCP tools: production's shape from read-only signals, a replica built from your working copy,
production-shaped load, and the replica's traces.

The server runs on your machine over stdio, because it needs your repo, Podman or Docker, and access to your observability.
Your IDE starts it; you don't run it by hand.

## Set up

Requirements: [uv](https://docs.astral.sh/uv/). No clone: `uvx` fetches prodproxy from [PyPI](https://pypi.org/project/prodproxy/) the first time and caches it. It is also in the MCP Registry as `io.github.ingaleniranjan365/prodproxy`.
The server starts in the project your IDE opened, so prodproxy's files go in that project's `.prodproxy/` folder. If the
project has no answers file yet, the agent calls `discover_project`, which drafts one from the repository and lists the
questions to ask you. A project with no observability at all needs no questions: `start_task` drafts a local-evidence
setup itself and the agent works from a local run with OpenTelemetry attached ([how](WITHOUT_PRODUCTION.md#local-evidence)).
Trying it on your own project: [VSCODE.md](VSCODE.md).

### VS Code

Install the [prodproxy extension](https://marketplace.visualstudio.com/items?itemName=ingaleniranjan365.prodproxy) from the VS Code Marketplace (Extensions, search "prodproxy"). It registers the MCP server for Copilot and sets up Claude Code.

One click: [Install in VS Code](https://insiders.vscode.dev/redirect/mcp/install?name=prodproxy&config=%7B%22type%22%3A%22stdio%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22prodproxy%22%2C%22mcp%22%5D%7D). Or one command (adds it to your VS Code profile, for every project):

```bash
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["prodproxy","mcp"]}'
```

Or per project, in `.vscode/mcp.json`:

```json
{
  "servers": {
    "prodproxy": {
      "type": "stdio",
      "command": "uvx",
      "args": ["prodproxy", "mcp"],
      "envFile": "${workspaceFolder}/.prodproxy/.env"
    }
  }
}
```

`envFile` is where read-only passwords go (for example `PRODPROXY_LOGS_PASSWORD=...`): VS Code started from the Dock
doesn't see your shell's variables, and `.prodproxy/.gitignore` keeps the file out of git. Then open Copilot Chat in
agent mode; the prodproxy tools show up in the tools list.

### Claude Code

The plugin is the easiest way: it adds the server, plus the `/prodproxy:fix-production-bug` and `/prodproxy:setup`
skills ([plugin](../plugins/prodproxy/README.md)).

```
/plugin marketplace add ingaleniranjan365/prodproxy
/plugin install prodproxy@prodproxy
```

Or the server alone:

```bash
claude mcp add prodproxy -- uvx prodproxy mcp
```

### JetBrains IDEs

Install the [prodproxy plugin](https://plugins.jetbrains.com/plugin/37600-prodproxy) from Settings > Plugins >
Marketplace (IntelliJ IDEA, PyCharm, GoLand, WebStorm and the others, 2025.2 and later), then run
*Tools > Set Up prodproxy* in the project. It writes the server for Claude Code and Junie and copies the JSON for AI
Assistant ([plugin](../jetbrains/README.md)). Without the plugin, in AI Assistant: Settings > Tools > AI Assistant >
Model Context Protocol > Add, then paste
`{"mcpServers": {"prodproxy": {"command": "uvx", "args": ["prodproxy", "mcp"]}}}`.

### Settings for every editor

Read-only passwords can go in the project's `.prodproxy/.env` as `KEY=VALUE` lines; prodproxy reads it at start.
`PRODPROXY_PROJECT_DIR` sets the folder prodproxy works in (the plugin sets it to the open project).

To pick up a newer prodproxy, add `--refresh` after `uvx` once. Working on prodproxy itself? Use a clone instead:
`uv --directory /path/to/prodproxy run prodproxy-mcp` (relative paths are then relative to the clone, as in the demo).

Optional environment variables: `PRODPROXY_ANSWERS` (answers file; default `.prodproxy/answers.yaml` in the project),
`PRODPROXY_OUT` (default `.prodproxy/mcp`), `PRODPROXY_PORT` (trace store port, default 4318),
`PRODPROXY_GATE` (`on`, the default: the agent calls `assess_fit` first; `off`: no gate, as in the forced-prodproxy
experiments), `PRODPROXY_PLAIN_FIRST` (`ask`, the default; `advise`; or `off`), `PRODPROXY_LADDER` (`1` for the laddered playbook),
`PRODPROXY_LOCAL` (`auto`, the default: a project with no signals works from local evidence; `off`: ask for
`discover_project` first), `PRODPROXY_OTEL_ATTACH` (the otel-attach command), `PRODPROXY_CACHE` (where OpenTelemetry for
Python and Node is installed, default `~/.cache/prodproxy`).

## Services without a log store

A service that logs to stdout can still give prodproxy its logs. Set `app_logs: {mode: file, path: <log>, events:
<starts and exits, JSON lines>}` in the answers file. Each line must start with an ISO timestamp, as
`examples/lsmdb/supervisor.py` writes them. Every process restart becomes an incident window, so lines that spike after
a restart stand out the way lines after a dependency outage do. `production_logs` searches the same file. An example
is in [examples/lsmdb/lsmdb.answers.yaml](../examples/lsmdb/lsmdb.answers.yaml).

## Plain first

prodproxy's loop takes longer and uses more tokens than a normal fix, so the developer decides when to use it. At the
start of a task the agent asks them whether to go ahead with prodproxy or try a normal fix first. Production reads,
the replica and replays stay locked until `start_task` is called with `go_ahead=true`. No evidence is asked for. The
wording, and how the same idea picks the bugs prodproxy is tested on: [PLAIN_FIRST.md](PLAIN_FIRST.md).

## Tools

| Tool | What it does |
|---|---|
| `assess_fit` | (On main; in the next release after 0.3.1.) Called first, after reading the issue and the code: the agent answers a short checklist (is the cause in the code, would a unit test show it, does it cross components, does it depend on how the system runs, would a local run reproduce it) and names the user-facing flow. A bug a unit test pins down is fixed the normal way; the rest go through the loop. Signals then decide the mode (production or local), not whether. Unsure answers lean to the loop. Every decision is kept in `.prodproxy/mcp/gate.jsonl` so the gate can be scored |
| `discover_project` | Reads the repository (compose files, Dockerfiles, languages, OpenTelemetry, the observability stack, proto and OpenAPI files) and drafts `.prodproxy/answers.yaml`, with the questions only you can answer. Never reads the network or copies secrets |
| `start_task` | Records the task (what users see, the objective), the answers file and `go_ahead`, the developer's choice of prodproxy over a normal fix; the task goes at the top of CONTEXT.md. With no answers file and no signals in the repository, drafts a local-evidence setup (`mode: local`) from otel-attach's detection |
| `collect_production_signals` | Reads production's traffic shape and per-dependency latency (Jaeger), application logs (OpenSearch), metrics and DB shape; personal values come back as synthetic stand-ins, and with `privacy.review` on the developer approves each source first. Read-only; every read is recorded. Logs come back as templates: errors first, and the lines that spiked around each recorded incident |
| `production_logs` | Follow-up search of production's logs by text, level and time window, through the read-only login (proven before each search). Returns masked templates, counts and trace ids |
| `staging_data` | Rows from a staging database or pipeline named in the answers file, to see what the data looks like: one read-only SELECT, capped, through the privacy layer. With no arguments it lists what's configured. With `privacy.review` on, the developer approves each read ([security](SECURITY.md)) |
| `start_replica` | Builds the service from the working copy and runs it next to its real dependencies, with tracing (OpenTelemetry attached with no code changes where the service has none). Call again after editing code: it rebuilds |
| `stop_replica` | Stops the replica and removes its container |
| `replay_load` | Production-shaped load against the replica for a while, under a label such as `before` or `after`. In local evidence, runs `.prodproxy/scenario.yaml` instead: the requests and commands that reproduce the issue, each judged against what the scenario expects |
| `replica_traces` | The slowest traces, spans laid out in time, waits before the first downstream call, background spans that overlapped, and the log lines each trace wrote |
| `replica_logs` | The replica's own log lines (full text: it is your replica): by trace, text, level, or replay label |
| `run_project_tests` | (On main; in the next release after 0.3.1.) Runs the project's own tests (unit, and integration or end-to-end where they exist), with label `before` and `after`. A test that passed before and fails after is a regression: compare and record_fix then say the fix isn't proven |
| `compare_with_production` | Production vs every labelled replay, side by side, including each replay's log lines by level and top templates. In local evidence, "production" says none, and each replay shows its failed requests and commands |
| `read_context` | CONTEXT.md: task, production shape, replica traces, replays, harness log, approvals |
| `recall` | Past fixes on this project that match a symptom, a log line or the files in play ([project memory](KNOWLEDGE.md)) |
| `knowledge_map` | prodproxy's memory of the project as a graph: the index, or one node (a fix, lesson, file, log line, kind of bug) and its links |
| `record_fix` | Stores what happened in this task: cause, fix, how it was reproduced, what didn't work, lessons. Kept on this machine, outside the repo |
| `preflight_plan` | (On the `target-preflight` branch.) Drafts a preflight plan from a job script that runs on a cloud machine or in a container: its setup steps in order, and what is left out and why (GPU waits, uploads, the job's real work, conditional blocks). With `scan`, the binaries it calls with their flags, and its Python scripts ([preflight](PREFLIGHT.md)) |
| `preflight_run` | Runs plans on replicas of their targets: a spot machine from the job's image (`gce`), a container (`docker`) or this machine (`local`). Without `go_ahead` it starts nothing and returns the worst-case cost for the developer; it refuses above the plans' `max_usd`. Returns a run id at once |
| `preflight_report` | The reports of a preflight run: every failure with the lines that explain it, warnings, what passed, and what was left out |

Prompt: `prodproxy_playbook` (the loop: task and past fixes, collect, replica, replay, traces, fix, rebuild, replay, compare, record).

Approvals: a tool call you approve in your IDE counts as approval for prodproxy's read-only reads, and is recorded as such.

Logs: give prodproxy its own login whose role can only read the log indexes, and put its password in an environment
variable the answers file names (`password_env`); the MCP server reads it from the environment it starts in. For the
demo, `examples/otel-demo/opensearch-readonly.sh` creates the login and checks that a search works and a delete is refused.
prodproxy never writes to production.

## Example task: the OpenTelemetry demo's checkout

With the demo running and the planted bug applied (see [OTEL_DEMO_CHECKOUT.md](OTEL_DEMO_CHECKOUT.md)), open the demo repo in
VS Code and ask:

> Checkout is slow and orders go payment pending after a payment outage. Use prodproxy to reproduce it, find the root cause
> and fix it, then replay to prove the fix. Answers file: examples/otel-demo/checkout.answers.yaml

## Tested

Driven over stdio with the official MCP Python client: every tool, against a stand-in checkout (gRPC), stand-in cart and catalog,
and a stand-in Jaeger. The task reached CONTEXT.md, traces were captured, `before` and `after` replays compared,
and the replica was rebuilt between them.
