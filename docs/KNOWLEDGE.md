# Project memory: what prodproxy learns from each fix

Every task prodproxy helps with ends with a record of what happened. Each record says what was wrong, how the bug was
made to show, the cause, the fix, what didn't work, and the before/after numbers. The next task on the same project
starts from those records. Over many fixes, prodproxy builds a working knowledge of the project: which parts break,
how to reproduce each kind of problem quickly, and which tempting fixes have already failed.

That knowledge is not code, so it doesn't go in the repository. It stays on the developer's machine, the way chat
history stays on a phone until it is backed up.

## What is kept

| | What it is | Example |
|---|---|---|
| **Fix** | One record per task, whatever the outcome: task, symptoms, how it was reproduced, root cause, fix, what didn't work, files and functions changed, production's spiking log lines, before/after replay numbers | *Stale reads after merge*: merge swapped the index before flushing; reproduced with a 9-minute replay at 300 rps |
| **Lesson** | A short statement worth knowing next time: a fact about the system, a trap, a reproduction recipe | *Merges start about 2 minutes in; replay at least 9 minutes to see stale reads* |

This split follows research on agents that learn from past repairs. ExpeRepair keeps an episodic memory of concrete
repair examples and a semantic memory of abstract insights. SWE-Exp keeps experience from failed repairs as well as
successful ones.

## How an agent finds its way

The records form a graph. Nodes are fixes, lessons, files, functions, log templates, dependencies and kinds of bug.
Edges say how they connect: a fix *changed* a file, *showed* a log line, *taught* a lesson, is *related* to another
fix. Lessons *replace* older lessons.

![How fixes, lessons, files, log lines and kinds of bug link in prodproxy's memory](img/knowledge-graph.svg)

| Tool | When | What it returns |
|---|---|---|
| `start_task` | first call of every task | `past_fixes`: the three past fixes closest to the ticket |
| `knowledge_map()` | to see what is known | the index: current lessons, recent fixes, the files fixes change most, kinds of bug, with node ids |
| `knowledge_map(node=...)` | to follow a lead | one node and its links. For example, `file:src/Merge.java` lists every fix that changed it; a fix node includes its full record |
| `recall(text, files)` | to search | past fixes ranked by how well they match a symptom, a log line or the files in play |
| `record_fix(...)` | last call of every task | stores the record. The task text, replay numbers and log lines come from the session; the agent adds the cause, fix, reproduction, failed attempts and lessons |

## Keeping it honest as the code changes

Each fix and lesson stores a hash of every file it involved, taken when it was recorded. If those files have changed
since, `recall` and `start_task` report `changed_since` (how many of its files differ). The agent is told to check the
code before relying on it. A lesson that turns out wrong is superseded, not deleted, so its history stays visible.

## Where it lives, and backups

```
~/.prodproxy/knowledge/<project>-<id>/      # or $PRODPROXY_KNOWLEDGE_DIR
  INDEX.md        the entry point
  graph.json      nodes and edges
  lessons.json
  fixes/<date>-<title>.json and .md
```

The project id comes from the repository's origin URL, so every clone on the machine shares one memory. Nothing leaves
the machine unless the developer moves it:

```
prodproxy knowledge where                      # the folder
prodproxy knowledge index                      # what is known
prodproxy knowledge recall "stale reads"       # search
prodproxy knowledge show fix:2026-12-20-...    # one node
prodproxy knowledge export ~/backups/          # a .tar.gz backup
prodproxy knowledge import backup.tar.gz       # merge a backup, e.g. on a new laptop or from a teammate
```

No production row values are stored: only templates, counts and numbers that prodproxy already reports, plus what the
agent writes.

## In experiments

The blind with-and-without trials run with `PRODPROXY_KNOWLEDGE=off`, so no trial learns from an earlier one. Whether
memory helps is its own experiment, set up with `TRIAL_KNOWLEDGE_DIR` in `examples/lsmdb/experiment.sh`. Fix one bug
with memory on, then give a second, related bug to a fresh agent that has the first fix's memory. Compare that agent
with one that starts from nothing. That experiment is in [SUITE_PLAN.md](SUITE_PLAN.md).

## Sources

- [ExpeRepair: Dual-Memory Enhanced LLM-based Repository-Level Program Repair](https://arxiv.org/abs/2506.10484)
- [SWE-Exp: Experience-Driven Software Issue Resolution](https://arxiv.org/abs/2507.23361)
- [Zep: A Temporal Knowledge Graph Architecture for Agent Memory](https://arxiv.org/abs/2501.13956) (facts that carry
  their period of validity, which `changed_since` simplifies)
