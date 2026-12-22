# prodproxy for Claude Code

The Claude Code plugin for [prodproxy](https://github.com/ingaleniranjan365/prodproxy). It adds:

- **prodproxy's MCP server**: tools that read production's observability and staging data read-only (personal values replaced), build a replica of your service on
  your laptop, replay production-shaped traffic and recorded incidents, and keep a memory of proven fixes.
- **`/prodproxy:fix-production-bug`**: the loop from a ticket to a proven fix (reproduce, find the cause, fix, replay,
  prove, remember). Claude also uses it on its own when a ticket describes a bug that only shows in production.
- **`/prodproxy:setup`**: sets prodproxy up on a new project, drafting its answers file from the repository.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and git (the server can't start without them),
plus Docker or Podman if your service runs in containers, and whatever your service needs to build. If a tool the
replica needs is missing, Claude tells you what to install before it builds anything. The full list:
[Before you install](https://github.com/ingaleniranjan365/prodproxy#before-you-install). Then, in Claude Code:

```
/plugin marketplace add ingaleniranjan365/prodproxy
/plugin install prodproxy@prodproxy
```

If Claude Code says `Run /reload-plugins to apply`, do that. Or from your shell:
`claude plugin install prodproxy --marketplace ingaleniranjan365/prodproxy`.

## Use

Open your project and describe the bug like a ticket:

```
/prodproxy:fix-production-bug Users get "Connection terminated unexpectedly" after quiet spells; we can't reproduce it locally
```

prodproxy works in the open project. Its files go in `.prodproxy/` there, kept out of git. Read-only passwords go in
`.prodproxy/.env` (`PRODPROXY_LOGS_PASSWORD=...`).

More: [how it works](https://github.com/ingaleniranjan365/prodproxy#how-it-works), [MCP tools](../../docs/MCP.md),
[project memory](../../docs/KNOWLEDGE.md).

## What it runs and connects to

- **The MCP server** runs on your machine with `uvx`, from this repository's source at a pinned commit (see
  `.mcp.json`). uv downloads it and its Python dependencies from GitHub and PyPI the first time.
- **It reads** only what you name in `.prodproxy/answers.yaml`: your observability (Jaeger, OpenSearch, Prometheus,
  log files, a provider's event log) and, if you add them, staging databases. Every read is read-only and recorded.
  Passwords go in `.prodproxy/.env`, which you write, and are read only under the names your answers file gives them.
- **Personal values** in what it reads (emails, user IDs, IP addresses, card numbers) are replaced with consistent
  synthetic stand-ins before they reach Claude, prodproxy's store or the replica; secrets are dropped.
- **It runs your service** as a replica on your laptop, using the build and start commands in the answers file, and
  sends it production-shaped load. If the service has no OpenTelemetry, it can add it with
  [otel-attach](https://github.com/ingaleniranjan365/otel-attach), also fetched by `uvx` from GitHub.
- **It stores** what it learns in `.prodproxy/` in your project and in its project memory on your machine (`~/.prodproxy/knowledge`). Nothing is
  sent anywhere else: no telemetry, no analytics.
- **It never writes** to production, and never installs anything on your machine; if a tool is missing, Claude tells
  you what to install.

