# How prodproxy is built

Read as far as you need. Each layer adds detail to the one before it; stop when you have what you came for.

1. [One picture](#1-one-picture) — what prodproxy is, in 30 seconds
2. [The loop](#2-the-loop) — what happens during one task
3. [The parts](#3-the-parts) — the eight parts of the running system and what flows between them
4. [The files](#4-the-files) — which file does what
5. [The ideas behind it](#5-the-ideas-behind-it) — the design choices, and where each one lives

## 1. One picture

prodproxy is an MCP server that sits between production and your coding agent. It reads two things, read-only:
observability (traces, logs, metrics, a provider's incident log: what happened) and data (staging databases and
pipelines: what it happened to). It turns them into evidence the agent can use, with personal data replaced, and runs
a copy of the service on your laptop so the agent can reproduce a production bug, fix it, and prove the fix.

![prodproxy in one picture](img/overview.svg)

It is not another agent: your agent does the thinking and the editing, and prodproxy gives it observability, data and a place to test against both.

## 2. The loop

![The loop, step by step: 1 the agent gets the ticket; 2 prodproxy reads production; 3 starts a replica; 4 replays production-shaped load and the incident so the bug shows; then the fix loop, 5 find the cause, 6 fix, 7 replay after, 8 compare, back to 5 until the fix holds; 9 report a proven fix and record what was learned](img/agent-loop.svg)

| Step | Tool the agent calls | What comes back |
|---|---|---|
| Understand the task | `start_task` | the task recorded; past fixes on this project that look related |
| See observability | `collect_production_signals`, `production_logs` | traffic shape, latency per dependency, log templates, a provider's incidents; personal values as stand-ins |
| See the data | `staging_data` | a few rows from a staging database, through the same privacy layer |
| Reproduce | `start_replica`, `replay_load` "before" | the service built from your working copy, under production's traffic and its recorded incident |
| Diagnose | `replica_traces`, `replica_logs` | where the time went, and what the replica logged |
| Prove | `start_replica`, `replay_load` "after", `compare_with_production` | before and after, side by side; a note if failures are left |
| Remember | `record_fix`, `recall`, `knowledge_map` | the fix kept on your machine for the next task |

The full tool list, with arguments: [MCP.md](MCP.md).

## 3. The parts

Eight parts. Production's data enters at the readers and goes through the privacy layer before anything else sees it.

| Part | What it does | Files |
|---|---|---|
| **Front door** | One pipeline, two ways in: MCP tools for agents, a command for people | `mcp_server.py`, `cli.py` |
| **Questions and consent** | Drafts the config from the repo, asks what only you know, records a yes before any read | `discover.py`, `local.py` (no signals: local evidence), `interview.py`, `approve.py`, `resolve.py` |
| **Production readers** | Read-only adapters: traces, logs, metrics, a provider's event log, database shape | `sources/*.py`, `logtemplates.py` |
| **Privacy and review** | Personal values become consistent stand-ins, secrets are removed; optionally you approve each source first; sandbox settings keep the agent off the raw files | `privacy.py`, `review.py`, `secure.py` |
| **Staging** | Read-only, capped reads of staging databases and pipelines | `staging.py` |
| **Memory and report** | Everything learned in one SQLite file and one CONTEXT.md; past fixes as a graph | `store.py`, `context.py`, `knowledge.py` |
| **Replica, traffic and outages** | A copy of the service from the code being changed; production-shaped load; recorded outages replayed in front of a dependency | `replica.py`, `loadgen.py`, `faultproxy.py` |
| **Replica traces and logs** | The replica's spans and log lines, so each replay can be measured | `tracestore.py`, `ui.html` |

How data moves: production → readers → privacy layer → store → CONTEXT.md and tool answers → agent. Replays read
synthesized copies of production's files, so the replica never holds a real value either. Details:
[SECURITY.md](SECURITY.md).

## 4. The files

![The architecture view: the parts of the running system, with the file cards inside each and what flows between them](img/architecture-map.png)

![The files view: the same cards grouped as the repository is laid out](img/code-map.png)

The [interactive map](https://ingaleniranjan365.github.io/prodproxy/map/) switches between the two views and moves
the same file cards into place; selecting a card shows what the file does, its main functions and which files use it.
The map and these two pictures were last updated on 20 Dec 2026, before the privacy, review and staging files
(`privacy.py`, `review.py`, `secure.py`, `staging.py`) were added; the table in layer 3 includes them.

## 5. The ideas behind it

| Idea | What it means here | Where |
|---|---|---|
| **Harness, not agent** | Works with any MCP client: 15 tools and a playbook prompt. The agent decides what to call next. | `mcp_server.py` |
| **Proof by replay** | "Fixed" means the same incident, replayed under the same load, now measures healthy. | `compare_with_production` |
| **Time-shifted incidents** | An outage found in production's traces or a provider's event log is replayed in front of the replica, on the load's clock, even if it happened last week. | `faultproxy.py`, `sources/jaeger.py`, `sources/depevents.py` |
| **Production twin** | Built from the code being changed, next to its real non-production neighbours, under production-shaped HTTP or gRPC traffic. | `replica.py` |
| **Evidence, not dumps** | The agent gets one compact CONTEXT.md and log templates with counts, not raw telemetry. | `context.py`, `logtemplates.py` |
| **Privacy by default** | Production's personal values never reach the agent, the store or the replica; you can review each source first. | `privacy.py`, `review.py` |
| **Read-only, proven** | Every production read is approved and recorded; logins are proven read-only before use; secrets are never stored. | `approve.py`, `sources/db.py`, `sources/opensearch.py` |
| **The developer chooses** | The heavy loop starts only when you choose it over a normal fix. | `start_task(go_ahead=…)`, [PLAIN_FIRST.md](PLAIN_FIRST.md) |
| **Local memory** | Each fix is recorded on your machine and linked into a graph of files, log lines and kinds of bug. | `knowledge.py`, [KNOWLEDGE.md](KNOWLEDGE.md) |
| **Stateful tools** | One replica stays alive across tool calls, so the agent can edit, rebuild and replay without starting over. | `mcp_server.py` |
