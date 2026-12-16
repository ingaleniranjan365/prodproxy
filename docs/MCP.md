# prodproxy as an MCP server

Your coding agent (VS Code, Claude Code, Cursor) runs the loop and edits the code. prodproxy gives it a production-like
sandbox through MCP tools: production's shape from read-only signals, a replica built from your working copy,
production-shaped load, and the replica's traces.

The server runs on your machine over stdio, because it needs your repo, Podman or Docker, and access to your observability.
Your IDE starts it; you don't run it by hand.

## Set up

Requirements: [uv](https://docs.astral.sh/uv/), a clone of prodproxy, and an answers file for your service
(for example `examples/otel-demo/checkout.answers.yaml`).

### VS Code

Add `.vscode/mcp.json` to the repo you work in (or to your user settings):

```json
{
  "servers": {
    "prodproxy": {
      "type": "stdio",
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/prodproxy", "run", "prodproxy-mcp"]
    }
  }
}
```

Then open Copilot Chat in agent mode; the prodproxy tools show up in the tools list.

### Claude Code

```bash
claude mcp add prodproxy -- uv --directory /absolute/path/to/prodproxy run prodproxy-mcp
```

Optional environment variables: `PRODPROXY_ANSWERS` (default answers file), `PRODPROXY_OUT` (default `.prodproxy/mcp`),
`PRODPROXY_PORT` (trace store port, default 4318). Relative paths are relative to the prodproxy directory.

## Tools

| Tool | What it does |
|---|---|
| `start_task` | Records the task (what users see, the objective) and the answers file; the task goes at the top of CONTEXT.md |
| `collect_production_signals` | Reads production's traffic shape and per-dependency latency (Jaeger, logs, metrics, DB shape). Read-only; every read is recorded |
| `start_replica` | Builds the service from the working copy and runs it next to its real dependencies, with tracing. Call again after editing code: it rebuilds |
| `stop_replica` | Stops the replica and removes its container |
| `replay_load` | Production-shaped load against the replica for a while, under a label such as `before` or `after` |
| `replica_traces` | The slowest traces, spans laid out in time, waits before the first downstream call, and background spans that overlapped |
| `compare_with_production` | Production vs every labelled replay, side by side |
| `read_context` | CONTEXT.md: task, production shape, replica traces, replays, harness log, approvals |

Prompt: `prodproxy_playbook` (the loop: task, collect, replica, replay, traces, fix, rebuild, replay, compare).

Approvals: a tool call you approve in your IDE counts as approval for prodproxy's read-only reads, and is recorded as such.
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
