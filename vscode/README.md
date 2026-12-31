# prodproxy for VS Code

On the [VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=ingaleniranjan365.prodproxy).

**Observability is all your AI agent needs.** prodproxy gives coding agents production's observability (traces,
logs, metrics, a provider's incident log) and the data behind it (staging databases and pipelines), read-only and
with personal values replaced. It runs a copy of your service on your machine, so the agent can reproduce a
production bug, fix it, and prove the fix by replaying the same traffic and the same outage.

No observability yet? prodproxy works anyway: it attaches OpenTelemetry to a local run of your service, with no code
changes, and proves the fix on a scenario written from the issue, labelled as local evidence.

**Preflight:** agents check a job's setup on a cheap copy of its cloud target before deploying.

## What this extension does

- **Registers prodproxy's MCP server with VS Code.** Copilot's agent mode lists it under MCP servers for every
  folder you open, with nothing to configure. Each workspace folder gets its own server, working in that folder.
- **prodproxy: Set Up for Claude Code** adds the same server to the project's `.mcp.json`, keeping every other
  server in that file.
- **prodproxy: Open the Guide** opens the website.

It never changes a file without you running a command.

## Requirements

[uv](https://docs.astral.sh/uv/getting-started/installation/). The server is the open-source
[prodproxy](https://pypi.org/project/prodproxy/) package, run as `uvx prodproxy mcp`; uv fetches it the first time.
Podman or Docker for the local replica.

## Use it

Open your project, start agent mode in Copilot Chat, and give the agent the ticket, for example *"Checkout hangs
after a payment outage. Use prodproxy to reproduce it, fix it and prove the fix."* The first time, the agent asks
you a few questions about your services and drafts prodproxy's answers file.

Source, results and docs: [GitHub](https://github.com/ingaleniranjan365/prodproxy) and the
[website](https://ingaleniranjan365.github.io/prodproxy/). Also for
[JetBrains IDEs](https://plugins.jetbrains.com/plugin/37600-prodproxy).

## Building and publishing

```bash
cd vscode
npm ci
npm run compile && npm test
npm run package          # prodproxy-<version>.vsix
code --install-extension prodproxy-*.vsix
```

CI builds the `.vsix` on every change (`.github/workflows/vscode.yml`). A manual run with *publish* ticked
publishes it to the Visual Studio Marketplace (`VSCE_PAT` secret) and Open VSX (`OVSX_PAT` secret), for Cursor and
other editors built on VS Code.
