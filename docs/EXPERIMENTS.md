# Does prodproxy help a frontier coding agent?

Claude Code was run on the same ticket, with and without prodproxy, and one grader scored every fix the same way.
How to run it: `examples/otel-demo/experiment/run.sh`. Each run's tickets, fixes and grades go to
`examples/otel-demo/experiment/results/` (`publish.sh`).

## Run 1: 17 Dec 2026, Opus 5.5, the payment-pending bug

**Setup**
- **Bug:** the planted bug in the Astronomy Shop's checkout. After a payment outage, the job that charges pending
  orders holds every payment slot for its whole batch. New checkouts wait 8 s, go "payment pending" themselves, and
  the backlog snowballs.
- **Both arms:** the same ticket and the same model. Both could read and edit code, use go build and test, and curl
  production's Jaeger, OpenSearch (read-only) and Prometheus.
- **prodproxy arm:** also had the prodproxy MCP tools.
- **Grader:** builds the fix and replays production-shaped orders at 4x today's quiet traffic, with a 90 s payment
  outage. It scores only the orders placed after the gateway is back.

**Results**

The Mac went to sleep during the third pair and finished it when it woke.

| Trial | Agent time | Pending after outage | Over 5 s after outage | Pending a minute later |
|---|---|---|---|---|
| no fix (baseline) | - | 92% | 95% | 94% |
| plain-1 | ~3 min | 14% | 0% | 0% |
| plain-2 | ~3 min | 7% | 0% | 0% |
| prodproxy-1 | ~25 min | 14% | 0% | 0% |
| prodproxy-2 | ~39 min | 0% | 0% | 0% |
| plain-3 | ~3 min | 9% | 0% | 0% |
| prodproxy-3 | ~22 min | 4% | 0% | 0% |
| **mean, plain** | ~3 min | 10% | 0% | 0% |
| **mean, prodproxy** | ~29 min | 6% | 0% | 0% |

**What it says**
- Every fix removed the snowball, with or without prodproxy.
- Without prodproxy the agent was about 10x faster. The defect sits in one function and the ticket's symptoms point
  at it, so reading the code is enough.
- prodproxy's fixes left fewer orders pending right after the outage (6% against 10% on average). With three
  trials per arm, that is not evidence.
- The fixes still need reading by hand. A fix can pass the grader and still drop behaviour customers rely on.
- **A flaw in the setup:** the agents worked in the shop's own clone, with the bug's commit in its history, and both
  arms were allowed `git log`. An agent could read the diff that planted the bug. The transcripts will show whether
  any did. From run 2 on, agents work in a copy of the shop with no history.

**What it doesn't say.** This bug is a code-visible version of a common production failure: a background job
starving a shared pool. In real systems the starvation usually isn't in one file. Work fans out across threads and
instances, and the pool limit is set in deployment config. That is the kind of bug prodproxy is for, and this run
didn't test it.

## Keeping trials blind

A trial must not know anything an earlier trial learned, and must not be able to read how the bug was planted. These
are the rules every run follows (`examples/otel-demo/experiment/run.sh` enforces them):

- **No git history.** Agents work in `shop-trial`, a copy of the shop exported with `git archive` and committed fresh
  as one commit, so no earlier commit can show the planted bug.
- **No memory between sessions.** Claude Code carries knowledge across sessions through CLAUDE.md files and auto
  memory, its own notes in `~/.claude/projects/<project>/memory/`. Auto memory is keyed by the repository, so every
  trial in `shop-trial` would share it.
  - Trials run with auto memory off (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, `autoMemoryEnabled: false`).
  - They don't load user settings or the user's `~/.claude/CLAUDE.md` (`--setting-sources project,local`).
  - They don't save their transcript (`--no-session-persistence`); the run keeps its own copy.
  - They can't read outside the trial copy (`blockReadsOutsideWorkingDirectories`).
  - Before and after each trial, Claude Code's folder for `shop-trial` is wiped.
- **Nothing else is touched.** These switches apply only to the trial sessions. The developer's own Claude Code
  settings, memory and CLAUDE.md files stay as they are.
- **Same tools in every arm.** The arms differ only in the prodproxy MCP server and its playbook.

## Next

1. **Bugs from real outages.** [OUTAGES.md](OUTAGES.md) maps public postmortems of software outages to bugs the
   forked shop can host.
   - Built so far: `payment-redos`, after Cloudflare's 2019 and Stack Overflow's 2016 regex outages. The trigger is a
     customer record only production has, and the symptom shows in checkout while the cause is in payment.
   - The rest are planned.
2. **A laddered harness, built as the `ladder` arm** (`PRODPROXY_LADDER=1`). prodproxy must not slow down an agent
   that can solve the problem on its own:
   - **Rung 1:** the code plus cheap production evidence: the incident digest, the log templates and the slow spans,
     in seconds.
   - **Rung 2:** a replica and a replay, only when the evidence and the code don't explain the incident, or to prove
     a fix that touches concurrency, timeouts, retries or capacity.
   - **Rung 3:** wider replays, only when rung 2 doesn't reproduce the incident.
3. **Run 2**, with three arms (plain, full prodproxy, ladder), symptoms-only tickets, a history-free copy of the
   shop, and fixes reviewed by hand. Start it with `examples/otel-demo/experiment/overnight.sh`. The prodproxy arms run
   with `PRODPROXY_PLAIN_FIRST=off`, so the arms stay independent.
4. **LSM-DB run 1 (done, 19 Dec):** a real project, judged on reliability and performance
   ([results](../examples/lsmdb/results/20261219-run1/README.md)). Both arms fixed the data loss. Plain's version
   was 39% slower, though its report claimed it was faster. prodproxy's version kept the original's speed, at 30%
   more cost.
5. **LSM-DB, next:** a repeat of `restart-loss` to see whether run 1 holds, and a new scenario, `merge-stale`
   (stale reads with no restarts, from the merge), with `examples/lsmdb/batch.sh`. After LSM-DB, the same
   competition on other projects. A good project has a real service with its own build and an HTTP or gRPC
   interface, a failure that shows only under production-shaped traffic, faults or data, and a judge that
   measures it without the agents seeing it.
6. **Run 3, plain first** ([PLAIN_FIRST.md](PLAIN_FIRST.md)): plain runs on every candidate first; prodproxy runs only
   on the bugs where plain fixes fail the grader, and its ticket includes the failed fix and its grade. The first candidate from a
   real project is LSM-DB's restart loss.
