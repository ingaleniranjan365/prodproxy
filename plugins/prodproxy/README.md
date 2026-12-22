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
