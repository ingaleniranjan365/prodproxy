"""Is this bug worth prodproxy's loop? Two levels, decided after the agent has read the issue and the code.

Level 1, the nature of the bug: the agent answers a short checklist. A bug whose cause is visible in the code and that
a unit test would show is fixed the normal way; prodproxy steps aside. A bug that crosses components, depends on how
the system runs (timing, load, a dependency, real data), or that the code alone doesn't explain, goes through the loop.

Level 2, the signals: they decide how the loop runs, not whether. With production or staging signals, prodproxy reads
them; without, it works from a local run with tracing attached.

Accuracy first: when the checklist is mixed or unsure, the loop runs. And a skipped bug escalates: if the normal fix
fails its tests, or the developer says it's still broken, the agent calls start_task.

Every answer and decision is kept, so the gate itself can be scored against outcomes.
"""
from __future__ import annotations

QUESTIONS = {
    "cause_visible_in_code": "Having read the issue and the code, can you point to the cause in the code?",
    "unit_test_shows_it": "Would a unit test (no running services) show the bug before the fix and pass after?",
    "crosses_components": "Does the behaviour cross several components or services (client and server, queue and "
                          "worker, request through layers, scheduler and agent)?",
    "depends_on_runtime": "Does it depend on how the system runs: timing, concurrency, load, retries, a dependency "
                          "failing or slow, configuration, or real data?",
    "local_run_reproduces": "Could a local run of the service (with tracing) reproduce it faithfully?",
}


def decide(answers: dict, has_signals: bool) -> dict:
    """answers: QUESTIONS keys -> True / False / None (unsure)."""
    a = {k: answers.get(k) for k in QUESTIONS}
    visible, unit, crosses, runtime, local = (a[k] for k in QUESTIONS)
    reasons = []
    if visible is True and unit is True and not (crosses is True and runtime is True):
        verdict = "skip"
        reasons.append("the cause is in the code and a unit test shows it")
        if crosses or runtime:
            reasons.append("it touches " + ("several components" if crosses else "running behaviour")
                           + ", but a unit test still pins it down")
    else:
        verdict = "use"
        if runtime:
            reasons.append("it depends on how the system runs")
        if crosses:
            reasons.append("it crosses several components")
        if visible is not True:
            reasons.append("the code alone doesn't show the cause" if visible is False else "unsure where the cause is")
        if unit is not True:
            reasons.append("a unit test wouldn't show it" if unit is False else "unsure a unit test would show it")
    mode = None
    if verdict == "use":
        mode = "production" if has_signals else "local"
        if not has_signals and local is False:
            reasons.append("no production or staging signals, and a local run may not reproduce it: say so in the result")
    advice = {
        "skip": ("Fix it the normal way and run the project's tests; prodproxy steps aside. If the fix fails its tests, or "
                 "the developer says it's still broken, call start_task to escalate to prodproxy."),
        "use": ("Use prodproxy's loop: call start_task with go_ahead=true. "
                + ("It will read production or staging signals." if has_signals else
                   "There are no production or staging signals, so it works from a local run with tracing.")),
    }[verdict]
    return {"verdict": verdict, "mode": mode, "answers": a, "reasons": reasons, "advice": advice}
