# prodproxy

### Your coding agent has never seen production. prodproxy shows it.

A ticket said *"checkout hangs after a payment outage."* Claude Code, given only that ticket and prodproxy, replayed
the recorded outage against a copy of checkout, found the root cause, fixed it, and proved the fix by replaying the
same outage again:

![Checkout p95 latency in the replica, same replayed outage and load: 8,034 ms before the fix, 478 ms after](docs/img/before-after.svg)

## How it works

Coding agents check their work against unit tests and mocks, but production bugs live in production's traffic, data
and incidents. prodproxy is **not another agent**. It's a **harness** around the agent you already use, over MCP:

1. It reads your production observability, read-only and with your approval.
2. It builds a **replica** of the service on your laptop, from the code being changed.
3. It replays production-shaped traffic and **recorded incidents** against the replica.
4. The agent gets the evidence, fixes the code, and replays again: **reproduce → diagnose → fix → prove**.
5. It **remembers** each fix (cause, how it was reproduced, what didn't work) on your machine, so the next task on
   the project starts from what earlier ones learned ([project memory](docs/KNOWLEDGE.md)).

![The loop, step by step: 1 the agent gets the ticket; 2 prodproxy reads production; 3 starts a replica; 4 replays production-shaped load and the incident so the bug shows; then the fix loop, 5 find the cause, 6 fix, 7 replay after, 8 compare, back to 5 until the fix holds; 9 report a proven fix and record what was learned](docs/img/agent-loop.svg)

## Does it help?

| | Plain Claude Code | Claude Code with prodproxy |
|---|---|---|
| **LSM-DB**: a Java key-value store loses data around restarts (runs [1](examples/lsmdb/results/20261219-run1/README.md), [2](examples/lsmdb/results/20261220-run2/README.md)) | Fixed the data loss both times. In run 1 its version was **39% slower**, though its report claimed it was faster; in run 2 it was as fast, in half the time | Fixed the data loss and **kept the original's speed** both times; 7–30% more cost |
| **LSM-DB**: stale reads with no restarts, from the merge ([run 3](examples/lsmdb/results/20261220-run3-merge-stale/README.md)) | Fixed it in 13 minutes; its version was the faster one | Fixed it in 26 minutes, for 28% less cost |
| **LSM-DB**: big frames acknowledged, then lost; only production knows their size (runs [4](examples/lsmdb/results/20261220-run4-big-values/README.md), [5](examples/lsmdb/results/20261220-run5-big-values/README.md)) | Guessed whether to store or reject big frames: rejected them in run 4 (**not fixed**), stored them in run 5 (fixed); 35–45 minutes | Saw production's frame sizes and stored them **both times** (fixed); 17–18 minutes, and cheaper |
| **Astronomy Shop**: checkout stalls after a payment outage ([the run](docs/OTEL_DEMO_CHECKOUT.md)) | not compared | Reproduced, fixed and proved it alone in 19 minutes: p95 **8,034 → 478 ms** |

Early results from five runs. On bugs visible in the code, both arms fix what they're given. On the one bug whose
trigger was outside the code, plain's fix depended on a guess and held once in two runs; prodproxy's held both times,
in half the time. prodproxy also over-claimed once ([experiments](docs/EXPERIMENTS.md)).

## When to use it

prodproxy's loop takes longer and uses more tokens than a normal fix. So at the start of a task your agent asks
whether to go ahead with prodproxy or try a normal fix first, and the choice is yours. It pays off when the fix has to
hold under real traffic, restarts or outages. Why: [PLAIN_FIRST.md](docs/PLAIN_FIRST.md).

## Quick start

No clone needed; [uv](https://docs.astral.sh/uv/) fetches prodproxy from GitHub:

```bash
claude mcp add prodproxy -- uvx --from git+https://github.com/ingaleniranjan365/prodproxy prodproxy-mcp                                                   # Claude Code
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["--from","git+https://github.com/ingaleniranjan365/prodproxy","prodproxy-mcp"]}'   # VS Code
```

Then give your agent the ticket, for example *"Checkout hangs after a payment outage. Use prodproxy to reproduce it,
fix it and prove the fix."* On a new project prodproxy reads the repository and drafts its own config, and the agent
asks you only what it couldn't find.

## Documentation

| | |
|---|---|
| **Understand it** | [Architecture](docs/ARCHITECTURE.md): the running system and the files, at two levels · [Interactive map](https://ingaleniranjan365.github.io/prodproxy/map/) |
| **Use it** | [On your own project in VS Code](docs/VSCODE.md) · [MCP setup and tools](docs/MCP.md) · [Project memory](docs/KNOWLEDGE.md) · [Without production's observability](docs/WITHOUT_PRODUCTION.md) · [Reference](docs/REFERENCE.md): signals, answers files, replicas, CLI, tests |
| **See the demo** | [The agent run on the Astronomy Shop](docs/OTEL_DEMO_CHECKOUT.md) · [Run the demo yourself](docs/DEMO.md) · [The planted bug](examples/otel-demo/bugs/README.md) |
| **The experiments** | [Overview and results](docs/EXPERIMENTS.md) · [Which bugs prodproxy is for, and the plan](docs/WHERE_IT_FITS.md) · [The 100-case suite](docs/SUITE_PLAN.md): [status](suite/STATUS.md), [backlog](suite/BACKLOG.md), [tracker](suite/README.md) · [Plain first](docs/PLAIN_FIRST.md) · [LSM-DB competition](examples/lsmdb/README.md) · [Bugs from real outages](docs/OUTAGES.md) |
| **History** | [Match me](docs/matchme/README.md), the first test bed, with its local and GKE stacks |

## Status

**Works today:** end to end with Claude Code on the Astronomy Shop (Go, gRPC, containers) and on LSM-DB (Java, a log
file and restarts), and from the CLI on a FastAPI + LLM service. It installs straight from GitHub and drafts its own
config on a new project.

**Next:** a Claude Code plugin, so prodproxy installs in two commands and can be listed in Anthropic's plugin
directory ([backlog](suite/BACKLOG.md)); repeat runs and new scenarios on LSM-DB, then other projects; a run in VS Code on an unrelated project;
staging as a stand-in for production; keep incidents in prodproxy's own store so short trace retention can't lose
them.

## License

[Apache 2.0](LICENSE): free to use, change and redistribute, commercially too, with an explicit patent grant.
