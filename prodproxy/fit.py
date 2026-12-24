"""Is this the kind of bug prodproxy is for? A quick, transparent check at start_task.

prodproxy helps when a bug depends on how the service runs: traffic, timing, load, a dependency failing, data that
only production has. It adds cost and no evidence when the bug is visible in the code and a unit test shows it, which
is what most issue-tracker bugs are (a wrong result, a crash with a stack trace, a parser or linter rule, a type
error). SWE-bench-style tasks are that second kind: on 10 of them, prodproxy fixed no more than a plain agent and cost
about twice as much.

This is a keyword heuristic over the task text plus what the repository has, not a classifier. It says why, so the
agent and the developer can overrule it.
"""
from __future__ import annotations

import os
import re

# Words that point at behaviour under real running conditions.
RUNTIME = [
    r"latenc", r"slow(er|ness|ly)?\b", r"time ?outs?\b", r"timed out", r"\bp9[59]\b", r"throughput", r"under load",
    r"\bload\b", r"traffic", r"spike", r"\bpeak", r"concurren", r"\brace\b", r"deadlock", r"\block(s|ed|ing)?\b",
    r"\bpool\b", r"exhaust", r"connection(s)? (drop|reset|refused|leak)", r"leak", r"\bOOM\b", r"out of memory",
    r"memory (grows|growth|usage)", r"\bcpu\b", r"retr(y|ies)", r"backoff", r"failover", r"fail ?over", r"outage",
    r"downstream", r"upstream", r"dependency", r"\b5\d\d\b", r"\b50[234]\b", r"intermittent", r"sporadic",
    r"only in prod", r"in production", r"production only", r"after (the )?deploy", r"since (the )?deploy", r"customers?",
    r"users? (see|report|get)", r"queue (backs? up|grows|lag)", r"\blag\b", r"cache (stampede|miss)", r"thundering herd",
    r"rate limit", r"\bdns\b", r"replica(tion)? lag", r"kafka|rabbitmq|redis|postgres|mysql|elasticsearch|opensearch",
]
# Words that point at a bug the code and a test show on their own.
STATIC = [
    r"traceback", r"stack ?trace", r"raises?\b", r"exception", r"TypeError|ValueError|KeyError|AttributeError|IndexError",
    r"NullPointer|panic", r"wrong (result|output|value|answer)", r"incorrect(ly)?", r"returns? (the )?wrong",
    r"expected .* (got|but)", r"should (return|be|output)", r"parse|parser|parsing", r"lint|linter|rule\b", r"formatter",
    r"\bregex", r"type (check|hint|annotation)", r"compile[rs]?\b", r"syntax", r"unit test", r"failing test",
    r"test fails", r"doctest", r"docs?\b", r"typo", r"deprecat", r"feature request", r"add (a |an )?(option|flag|support)",
    r"\bcli\b", r"argument", r"edge case", r"off[- ]by[- ]one", r"unicode|encoding",
]


def _hits(patterns, text):
    return sorted({m.group(0).lower() for p in patterns for m in re.finditer(p, text, re.I)})


def assess(task: str, answers: dict, local_mode: bool) -> dict:
    """{"verdict": "good" | "unclear" | "poor", "reasons": [...], "advice": "..."}"""
    rt, st = _hits(RUNTIME, task or ""), _hits(STATIC, task or "")
    has_signals = not local_mode
    kind = (answers.get("replica") or {}).get("kind")
    serves = kind not in ("none",) and bool((answers.get("replica") or {}).get("port") or (answers.get("replica") or {}).get("start"))
    reasons = []
    if has_signals:
        reasons.append("the project has production or staging signals to read")
    else:
        reasons.append("no production or staging signals: only local evidence")
    if not serves:
        reasons.append("nothing to run as a service (a library, CLI or compiler): no traffic to replay")
    if rt:
        reasons.append("the task mentions running conditions: " + ", ".join(rt[:6]))
    if st:
        reasons.append("the task reads like a bug the code and a test show: " + ", ".join(st[:6]))

    # The decision rests on evidence, not on keywords. With production or staging signals, the loop is what prodproxy is
    # for. Without them, on 24 SWE-rebench tasks (including 12 chosen for flows across several components), prodproxy
    # fixed no more bugs than a normal fix and cost 1.1 to 3.5 times as much; the keywords above didn't predict its two
    # wins or its losses. So without signals the default is to skip, and the developer can still ask for it.
    if has_signals:
        verdict = "good"
    elif os.environ.get("PRODPROXY_SKIP_ADVICE", "on").strip().lower() == "off":
        verdict = "unclear"
    else:
        verdict = "poor"
    advice = {
        "good": "This looks like what prodproxy is for: reproduce it under production-shaped conditions and prove the fix.",
        "unclear": ("It's not clear the bug depends on how the service runs. Read the code first; use prodproxy's loop if "
                    "the bug only shows under load, timing, a failing dependency or production data."),
        "poor": ("This repository has no production or staging signals, so prodproxy's loop would cost more time and "
                 "tokens without adding evidence it can check. Fix it the normal way and run the tests, and tell the "
                 "developer prodproxy was skipped. Use prodproxy only if they ask for it."),
    }[verdict]
    return {"verdict": verdict, "reasons": reasons, "advice": advice, "how": "production or staging signals decide; the task's "
            "words are listed as context only"}
