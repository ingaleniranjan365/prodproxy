---
name: fix-production-bug
description: Use when a bug shows up in production but not locally - errors or slowness after a quiet spell, under load, after an outage of a dependency, with real data sizes, or anything a ticket says "we can't reproduce". Reproduces it from production's read-only signals with prodproxy, fixes it, and proves the fix by replaying production's traffic and incidents.
argument-hint: "[the ticket: what users see, and when]"
---

# Fix a production bug with prodproxy

The ticket: $ARGUMENTS

You have prodproxy's MCP tools. They read production's observability (read-only, with the developer's approval), build
a replica of this service on this machine from the working copy, and replay production-shaped traffic and recorded
incidents against it. Work the loop below to the end without waiting on the developer, except for the things that are
theirs to decide (see "Ask only for what's theirs").

## The loop

1. **`start_task`** with the ticket. If it says there's no answers file, call **`discover_project`**, which drafts
   `.prodproxy/answers.yaml` from the repository. Work out what you can from the code; ask the developer only the open
   questions that the code and the signals can't answer, one at a time.
   - If it says **`mode: local`**, the project has no production or staging signals and prodproxy has set itself up.
     Skip step 3. Write `.prodproxy/scenario.yaml` from the ticket: the requests that show the bug, with what the
     response should be, and/or the commands that show it, such as the failing test. Then go on with step 4. In your
     report, say the proof is local evidence, not production data.
2. Read **past fixes** that `start_task` returns, and `recall` anything related. A lesson there may already tell you how
   to make this bug show up.
3. **`collect_production_signals`**: production's traffic shape, latency per dependency, recorded incidents, and log
   templates with counts. Use `production_logs` for follow-up questions. Take sizes, rates, timings and settings from
   here, not from guesses or from limits written in the code.
4. **`start_replica`**, then **`replay_load(label="before")`**. The bug must show before you change anything.
   - If it doesn't show, don't go back to reading code yet. Replay longer (up to production's full duration), heavier
     (`scale` up to production's peak), and with the recorded incidents. Check "Downstream incidents in production" in
     the context file.
   - If it still won't show, say so plainly in the report. Don't claim a cause you couldn't reproduce.
5. **`replica_traces`** and **`replica_logs`**: find where the time or the errors come from.
6. **Fix the cause, not the symptom.** A retry, a bigger timeout or a bigger pool that hides the failure isn't a fix
   if the failure still happens underneath. Prefer the smallest change that removes the cause.
7. **`start_replica`** again (it rebuilds from your edit) and **`replay_load(label="after")`** under the same
   conditions as "before".
8. **`compare_with_production`**: the fix is proven only when the symptom is gone under the same load, in the numbers
   and in the logs, and nothing got slower or started failing.
9. **`record_fix`**: what was wrong, how you reproduced it, the cause, the fix, what didn't work, and short lessons.
   prodproxy keeps it only if the before and after replays prove it.
10. **`stop_replica`** when you're done.

## Ask only for what's theirs

Ask the developer for approval to read production, and for choices about their product (for example, what the right
limit is when production shows two reasonable answers). Never ask them for facts production holds: sizes, rates,
timeouts, what happened during an incident. Look those up.

## Report

End with: the root cause in two or three sentences; what you changed; the before and after numbers from the replays;
anything you couldn't test and why; and one line, `FIX_STATUS: confirmed` only if the after replay proved it, otherwise
`FIX_STATUS: unconfirmed`.

Never change production. prodproxy only reads it, and every read is recorded.
