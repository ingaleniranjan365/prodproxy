# Try prodproxy on your own project in VS Code

You open a project you know, describe a production problem to the agent in VS Code's chat, and the agent uses prodproxy
to reproduce it on your laptop, fix it and prove the fix. prodproxy reads your repository first and drafts its own config,
so you only answer what it can't work out.

## What your project needs

- **It runs locally with Docker Compose or Podman Compose.** The replica runs as a container next to your real
  dependencies (database, other services), on the compose network. A service without containers works too; prodproxy
  then runs it as a process.
- **Recorded production signals prodproxy can read, read-only:**
  - traces in Jaeger, which give it the traffic shape and the incidents to replay;
  - logs in OpenSearch, through a login that can only read the log indexes;
  - optionally metrics in Prometheus.

  For a first try, a compose stack with its own Jaeger and OpenSearch plays "production", like the
  [demo](DEMO.md) does.
- **The service uses OpenTelemetry**, or runs on the JVM or Python, where prodproxy can add it without code changes, so
  the replica's traces and logs come back to prodproxy.

A good first project is one you know well, that already has a compose file, and where you can cause a problem on
purpose: an outage of a dependency, a slow query, a lock.

## 1. Install (once)

You need [uv](https://docs.astral.sh/uv/) and VS Code with GitHub Copilot Chat. Then:

```bash
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["--from","git+https://github.com/ingaleniranjan365/prodproxy","prodproxy-mcp"]}'
```

That adds prodproxy to your VS Code profile for every project. No clone: `uvx` fetches it from GitHub the first time.
To set it up for one project only, or to pass passwords, use `.vscode/mcp.json` instead (see [MCP.md](MCP.md)).

## 2. Start your stack and open the project

Start your compose stack as usual, then open the project folder in VS Code. prodproxy always works in the folder VS Code
opened: its files go in `.prodproxy/` there, with a `.gitignore` so they stay out of git.

## 3. Give the agent the problem

Open Copilot Chat, switch it to **Agent** mode, and check that the prodproxy tools are ticked in the tools list. Then
describe the problem like a ticket:

> Orders are slow since the payment provider had a short outage this morning. Use prodproxy to reproduce it, find the
> root cause, fix it and prove the fix.

On a new project the agent first calls `discover_project`. prodproxy reads the repository (compose files, Dockerfiles,
languages, OpenTelemetry, the observability stack, proto and OpenAPI files) and writes `.prodproxy/answers.yaml`:

- how to build and start the service as a replica on your compose network;
- where traces, logs and metrics are;
- how to load it.

Every guess can be edited; lines with `TODO` need you. The agent then asks you the open questions one at a time,
for example:
- which service to replicate;
- whether the local Jaeger is really where production's traces are;
- which request the load should send.

Values that look like secrets are never copied: they're passed through by name.

## 4. Watch the loop

After that the agent runs the same loop as in the demo, and VS Code shows each tool call:

1. **Collect** production's signals. Every read is approved by your tool call and recorded.
2. **Start** the replica from your working copy.
3. **Replay** the load under the label `before`, with the recorded incident.
4. **Find the cause** in the traces and logs, and fix the code.
5. **Rebuild and replay** under the label `after`.
6. **Compare** before and after.

`CONTEXT.md` in `.prodproxy/mcp/` is the written record: what prodproxy read, what it ran, the numbers, and every
approval. The trace UI is at http://127.0.0.1:4318 while the replica runs.

## Passwords for read-only logins

VS Code started from the Dock doesn't see variables you export in a terminal. Put read-only passwords in
`.prodproxy/.env` in your project, for example `PRODPROXY_LOGS_PASSWORD=...`, and point the server at it with `envFile`
in `.vscode/mcp.json` (see [MCP.md](MCP.md)). The file is ignored by git.

## If something's off

- **The first start fails or times out:** the first time, `uvx` downloads and builds prodproxy, which can take a minute. Run
  `uvx --from git+https://github.com/ingaleniranjan365/prodproxy prodproxy-mcp` once in a terminal (stop it with Ctrl+C), then restart
  the server in VS Code.
- **No prodproxy tools in the list:** run **MCP: List Servers** from the Command Palette, pick prodproxy and **Show Output**.
- **`uvx` not found:** VS Code started from the Dock may not have your shell's PATH. Use the full path from `which uvx` as
  the command.
- **The draft picked the wrong service:** ask the agent to call `discover_project` with the service name, or edit
  `.prodproxy/answers.yaml` yourself.
- **A newer prodproxy:** add `--refresh` after `uvx` once, or restart the server after `uv cache clean prodproxy`.
