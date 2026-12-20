# How prodproxy is built

Two views of the same code: the running system, and the files that make it up. The
[interactive map](https://ingaleniranjan365.github.io/prodproxy/map/) switches between them and moves the same file
cards into place, so you can see which file belongs to which part.

## The ideas, and where they live

| Idea | What it means here | Where |
|---|---|---|
| **Agent harness over MCP** | Works with Claude Code, VS Code, Cursor or any MCP client: 14 tools and a playbook prompt for the loop. The agent decides what to call next. | [`mcp_server.py`](../prodproxy/mcp_server.py) |
| **Closed-loop verification** | "Fixed" means the same incident, replayed under the same load, now measures healthy. | `compare_with_production` |
| **Time-shifted incident replay** | An outage found in production traces is replayed through a fault proxy in front of the replica, on the load's clock, even if it happened last week. | [`faultproxy.py`](../prodproxy/faultproxy.py), [`jaeger.py`](../prodproxy/sources/jaeger.py) |
| **Production twin** | The service is built from the code being changed and runs next to its real non-production neighbours, with production-shaped HTTP or gRPC traffic. | [`replica.py`](../prodproxy/replica.py) |
| **Context engineering** | The agent gets one compact `CONTEXT.md`, not raw telemetry. | [`context.py`](../prodproxy/context.py) |
| **Telemetry as the agent's senses** | The replica's spans and log lines land in prodproxy's own store, linked by trace. | [`tracestore.py`](../prodproxy/tracestore.py) |
| **Logs as evidence, not dumps** | Logs come back as templates with counts, with ids masked and errors first, plus the lines that spiked around an incident or a restart. | [`opensearch.py`](../prodproxy/sources/opensearch.py), [`textlogs.py`](../prodproxy/sources/textlogs.py), [`logtemplates.py`](../prodproxy/logtemplates.py) |
| **Guardrails and consent** | Every production read is approved and logged. Logins are proven read-only before use, secrets are never stored, and the agent gets a tool allowlist. | [`approve.py`](../prodproxy/approve.py), [`db.py`](../prodproxy/sources/db.py) |
| **The developer chooses** | The heavy loop starts only after the developer chooses it over a normal fix. See [PLAIN_FIRST.md](PLAIN_FIRST.md). | `start_task(go_ahead=…)` |
| **Project memory** | Each fix is recorded on the developer's machine (cause, reproduction, failed attempts, lessons) and linked into a graph of files, log lines and kinds of bug; the next task starts from it. See [KNOWLEDGE.md](KNOWLEDGE.md). | [`knowledge.py`](../prodproxy/knowledge.py) |
| **Stateful tools** | One replica stays alive across tool calls, so the agent can edit, rebuild and replay without starting over. | [`mcp_server.py`](../prodproxy/mcp_server.py) |

## Level 1: the running system

Each box is a part of the running system. The cards inside are the files that make it up, and the arrows show what
flows between the parts.

![The architecture view: Front door, Questions and consent, Production readers, Memory and report, Replica, Traffic and outages, Replica traces and logs, with what flows between them](img/architecture-map.png)

| Part | What it does | Files |
|---|---|---|
| Front door | One pipeline, two ways in: a command for people, MCP tools for agents | `mcp_server.py`, `cli.py` |
| Questions and consent | What signals exist, how to reach them, and a logged yes before any read | `discover.py`, `interview.py`, `approve.py`, `resolve.py` |
| Production readers | Read-only adapters; shapes, summaries and incidents come back, never row values | `sources/jaeger.py`, `sources/opensearch.py`, `sources/textlogs.py`, `logtemplates.py`, `sources/logs.py`, `sources/metrics.py`, `sources/db.py`, `sources/traces.py` |
| Memory and report | Everything learned, in one SQLite file and one CONTEXT.md | `store.py`, `context.py` |
| Replica | A copy of the service, built from the code being changed | `replica.py` |
| Traffic and outages | Production-shaped load, and recorded outages replayed in front of a dependency | `faultproxy.py`, `loadgen.py` |
| Replica traces and logs | The replica's spans and log lines, so a replay can be measured | `tracestore.py`, `ui.html` |

## Level 2: the files

The same cards, grouped the way the repository is laid out. Each card's colour is the part it belongs to in level 1.
In the interactive map, selecting a card shows what it does, its main functions, and which files use it.

![The files view: Ways in, Bookkeeping, Reading production, Replica and replay, the Astronomy Shop example, and Around the code](img/code-map.png)

Every function the map names was checked against the code when the map was last updated (20 Dec 2026).
