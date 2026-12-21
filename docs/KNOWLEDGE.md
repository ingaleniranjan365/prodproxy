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

## Issues: the newest answer for each problem

The memory works like LSM-DB, but with fuzzy keys. Every fix is filed as a new version of an **issue**. An issue's key
is composite: where the problem lives (the files), what kind of bug it is, and how it shows (the symptom's words and
production's log lines). Keys match by degree, not exactly. A new record joins the closest known issue when they are
alike enough (`ISSUE_MATCH`, 0.4 on a 0–1 scale: half from the words, 0.3 from the files, 0.2 from the kind); otherwise
it starts a new issue. The agent can also name the issue, or say `new`.

A lookup returns the **newest version that worked**, the way LSM-DB returns a key's newest value. Older versions stay
as history, and a newer attempt that failed is shown next to the answer, so the next agent knows what not to try. Over
time each issue becomes the project's current understanding of that problem, updated with every fix and never
overwritten.

| | LSM-DB | Project memory |
|---|---|---|
| Key | exact id | where + what kind + how it shows, matched by degree |
| Write | a new version of the key | a new fix filed under its issue |
| Read | newest value | newest fix that worked, plus history and the latest failed attempt |
| Old versions | merged away | kept, as history |

## How an agent finds its way

The records form a graph. Nodes are issues, fixes, lessons, files, functions, log templates, dependencies and kinds of bug.
Edges say how they connect: a fix *changed* a file, *showed* a log line, *taught* a lesson, is *related* to another
fix, is a *version of* an issue. Lessons *replace* older lessons.

![How fixes, lessons, files, log lines and kinds of bug link in prodproxy's memory](img/knowledge-graph.svg)

| Tool | When | What it returns |
|---|---|---|
| `start_task` | first call of every task | `past_fixes`: the three past fixes closest to the ticket |
| `knowledge_map()` | to see what is known | the index: current lessons, recent fixes, the files fixes change most, kinds of bug, with node ids |
| `knowledge_map(node=...)` | to follow a lead | one node and its links. For example, `file:src/Merge.java` lists every fix that changed it; a fix node includes its full record |
| `recall(text, files)` | to search | issues ranked by how well they match a symptom, a log line or the files in play; each with its newest working fix |
| `record_fix(...)` | last call of every task | stores the record. The task text, replay numbers and log lines come from the session; the agent adds the cause, fix, reproduction, failed attempts and lessons |

## Only proven runs change memory

Memory will be used by agents of every size, and a smaller model can be confidently wrong. A wrong lesson in memory
misleads every later task. So nothing reaches memory on an agent's word. `record_fix` checks this session's replays
first (`knowledge.proof`):

1. A **before** replay shows the problem: errors (at least 0.1%), or p95 latency over 1.5 times production's. Agents
   often run a short replay first and a longer one when the short one misses the problem, so any earlier replay of
   the old code counts, and the one that shows the problem most is used.
2. An **after** replay ran later, on **different code**: the replica was rebuilt with the change. Each replay carries
   a fingerprint of the code it ran (HEAD plus uncommitted changes and new files).
3. The after replay's code is the code **as it stands now**: nothing was edited after the proof.

Then the replays, not the agent, decide the outcome. It's **fixed** when the after replay's error rate is at most half
the before replay's and no higher than production's (or 0.5% when production's is unknown), or when p95 dropped to 70%
or less. It's **not fixed** when the problem is still there; that's a proven failed attempt, and it's kept because it
saves the next agent a dead end. The agent's own claim is stored next to it (`claimed_outcome`).

Anything that isn't proven goes to `quarantine/`, beside the fixes: a person can read it, but `recall` never returns
it, it isn't in the graph, and its lessons aren't added. Replacing a lesson (`supersede`) needs a proven run too.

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

First results: in two tests on LSM-DB ([run 11](../examples/lsmdb/results/20261221-run11-memory-merge-stale/README.md),
[run 12](../examples/lsmdb/results/20261221-run12-memory-big-values/README.md)), both arms fixed the bug, and the arm
with memory finished 27% and 35% faster for 39% and 26% less money. One pair each, so a first sign.

## Sources

- [ExpeRepair: Dual-Memory Enhanced LLM-based Repository-Level Program Repair](https://arxiv.org/abs/2506.10484)
- [SWE-Exp: Experience-Driven Software Issue Resolution](https://arxiv.org/abs/2507.23361)
- [Zep: A Temporal Knowledge Graph Architecture for Agent Memory](https://arxiv.org/abs/2501.13956) (facts that carry
  their period of validity, which `changed_since` simplifies)
