"""prodproxy as an MCP server, so any coding agent (VS Code, Claude Code, Cursor) can drive it from a task.

The agent's own loop does the thinking and edits the code; prodproxy supplies the production-like sandbox:
production's shape read from approved, read-only signals (traces, application logs, metrics), a replica built from the
agent's working copy, production-shaped load, and the replica's traces and logs.

Run:  uv --directory <path to prodproxy> run prodproxy-mcp   (stdio)
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import context, faultproxy, privacy, review
from .approve import Gate
from .cli import collect, leads, load_defaults, replay, serve_traces
from .resolve import resolve
from .sources import opensearch as ossrc
from .interview import load_answers
from .replica import Replica
from .store import Store

DEFAULT_ANSWERS = os.getenv("PRODPROXY_ANSWERS", "")
PROJECT_ANSWERS = ".prodproxy/answers.yaml"  # in the project the IDE opened (the MCP server's working directory)
DEFAULT_OUT = os.getenv("PRODPROXY_OUT", ".prodproxy/mcp")
TRACE_PORT = int(os.getenv("PRODPROXY_PORT", "4318"))

PLAYBOOK = """You are fixing a production problem with prodproxy, a production-like sandbox on this machine.

0. No answers file yet (start_task says so)? Call discover_project: it reads this repository and drafts
   .prodproxy/answers.yaml. Ask the developer its open questions, one at a time, edit the file with their answers
   (and anything you can work out from the code, such as a load script), then continue. If it lists
   prerequisites_missing (Docker or Podman, Node, a JDK...), tell the developer what to install, with the link it gives;
   don't install it yourself. start_replica checks again and says the same if they're still missing.
1. start_task: record the task (what the customer sees, the objective: reproduce, root-cause, fix) and the answers file.
   The answers file says where production's signals are, how to build and run the service, and how to load it.
   start_task also returns past fixes on this project that look related (past_fixes). Read them first: how the bug was
   reproduced, what the cause was, what didn't work. knowledge_map walks prodproxy's memory of the project (fixes,
   lessons, files, log lines); recall searches it. A past fix marked changed_since may no longer match the code.
2. collect_production_signals: read production's traffic shape, per-dependency latency and application logs (read-only,
   approved, logged). Personal and secret values come back as synthetic stand-ins, consistent across signals; work with
   them as they are and never try to recover real values. If the developer reviews signals first (privacy.review), tell
   them what collect_production_signals asks you to, and wait. If the bug turns on what the data looks like (business
   rules, a pipeline's output), call staging_data: it lists staging databases and pipelines, or tells you what to ask
   the developer for when there are none. Staging rows next to production's signals often explain business logic. Logs come back as templates with counts: which lines spiked during a recorded incident, and which
   stayed elevated after the dependency recovered. production_logs answers follow-up questions about them.
3. start_replica: build the service from the working copy and run it next to its real dependencies, with tracing.
4. replay_load (label "before"): send production-shaped traffic; compare with production. Dependency incidents recorded
   in production (an outage, a slowdown) are replayed in front of the replica during the load when the answers file lists
   replica.faults, so the trigger reproduces without anything happening live. If the symptom still doesn't show,
   check "Downstream incidents in production" in CONTEXT.md and the fault schedule in the harness log.
5. replica_traces: find where the time goes. Look for gaps (time inside a span with no child doing work: waiting
   on a lock, pool or queue), background spans that overlap the slow requests, and calls inside loops. Each trace comes
   with the log lines it wrote; replica_logs searches the replica's logs (full lines: it is your replica, not production).
6. Find the root cause in the code and fix it with your own edit tools. Explain the cause in one or two sentences.
   Before the fix, run_project_tests(label="before"); after it, run_project_tests(label="after"). Any test that passed
   before and fails after means the fix isn't proven.
7. start_replica again (it rebuilds from the edited code), then replay_load with label "after" under the same conditions.
8. compare_with_production: show before vs after, latency and log lines. The fix is proven only when the symptom is gone
   under the same load, in the numbers and in the logs. If the "after" replay still shows the symptom anywhere, including
   during a replayed incident, the ticket's ask is not met: say so, and don't call the fix confirmed, even if you judge
   the rest to be outside this code.
9. read_context: CONTEXT.md is the written record to hand to a reviewer.
10. record_fix: what was wrong, how you reproduced it, the cause, the fix, what didn't work, and short lessons for the
   next task on this project. Record it even when the fix did not hold (outcome "not_fixed"): failures teach too.
   It stays on this machine, outside the repository.
start_task also says whether the bug fits prodproxy (fit). prodproxy is for bugs that depend on how the service runs:
traffic, timing, load, a failing dependency, production data. When fit is "poor" (a bug the code and a unit test show,
like most issue-tracker bugs), tell the developer, and fix it the normal way unless they still want prodproxy.
Never change production. prodproxy only reads production signals, and every read is recorded. Never read production's
raw files, prodproxy's privacy key or a review decision yourself: use the tools.

No production or staging signals (start_task says mode "local")? Same loop, on local evidence:
- start_task drafts the answers file itself; there is nothing to collect. Check the replica's start command it guessed.
- Write .prodproxy/scenario.yaml from the issue: the HTTP requests that show the problem (with what the response should
  be) and/or the commands that show it, such as the test that fails. A scenario that passes before your fix doesn't
  reproduce the issue: change it until "before" shows the problem.
- start_replica (OpenTelemetry is attached without code changes), replay_load "before", replica_traces and replica_logs
  to see why, fix, start_replica again, replay_load "after", compare_with_production. Say in your answer that the proof
  is local evidence, not production data.

Before a job runs on a cloud machine or in a container (a training run on a GPU VM, a deploy), check its setup first:
preflight_plan drafts the job's setup steps from its script, and preflight_run runs them on a cheap copy of the target
(same image, no GPU), keeping going after each failure, so every setup failure shows in one run with the lines that
explain it. Show the developer the plan's steps and the cost preflight_run quotes, and wait for their yes."""

# The laddered playbook (PRODPROXY_LADDER=1): climb only as far as the problem needs, so a bug the code and the
# production evidence already explain costs seconds, not a replica build and replays.
LADDER_PLAYBOOK = """You are fixing a production problem with prodproxy. Climb only as far as you need; each rung costs more time.

0. No answers file yet (start_task says so)? Call discover_project and fill in .prodproxy/answers.yaml with the developer;
   if it lists prerequisites_missing, ask the developer to install them first.
Rung 1, evidence (seconds): start_task, then collect_production_signals: production's traffic shape, per-dependency
   latency, slow spans and log templates (which lines spiked during an incident and which stayed elevated after it).
   Read the code those signals point at. If the code and the evidence together explain every symptom in the ticket, fix
   it with your own edit tools and say how the evidence supports the cause. Stop here unless step 2 applies.
Rung 2, replica (minutes): go on to start_replica, replay_load "before", replica_traces, your fix, start_replica again,
   replay_load "after" and compare_with_production when any of these is true:
   - the evidence does not explain a symptom, or two causes fit it;
   - the fix changes concurrency, pools, locks, timeouts, retries, queues or capacity, where a wrong fix looks right
     in the code and only fails under production-shaped load;
   - you cannot show the cause in production's numbers or logs.
Rung 3, wider replay: only when rung 2 does not reproduce the symptom: more load (replay_load scale), a longer replay,
   or the dependency incidents listed under "Downstream incidents in production" in CONTEXT.md.
Before rung 1, read past_fixes from start_task (prodproxy's memory of this project); knowledge_map and recall go deeper.
At the end, read_context: CONTEXT.md is the record for a reviewer. Say which rung you stopped at and why. Then record_fix:
the cause, how it was reproduced, the fix, what didn't work and lessons for next time (kept on this machine).
Never change production. prodproxy only reads production signals, and every read is recorded."""

if os.environ.get("PRODPROXY_LADDER", "").strip().lower() in ("1", "true", "yes"):
    PLAYBOOK = LADDER_PLAYBOOK

# Plain first: prodproxy is the heavy option, and the developer decides when it's worth it. No evidence is asked for
# or judged: the agent puts the choice to the developer and passes go_ahead=true once they choose prodproxy.
# ask (default): production reads, the replica and replays wait for start_task(go_ahead=true).
# advise: the agent passes the choice on, but nothing is blocked. off: no choice (the with/without experiments).
PLAIN_FIRST = os.environ.get("PRODPROXY_PLAIN_FIRST", "ask").strip().lower()
PLAIN_FIRST = {"require": "ask"}.get(PLAIN_FIRST, PLAIN_FIRST)
if PLAIN_FIRST not in ("ask", "advise", "off"):
    PLAIN_FIRST = "ask"
PLAIN_FIRST_MESSAGE = (
    "prodproxy is the heavy option. It reads your production signals, rebuilds the service locally, replays "
    "production-shaped traffic against it, and keeps fixing and replaying until the fix holds under that traffic. That "
    "takes longer and uses more tokens than a normal fix, but it finds what code reading and unit tests miss. Most bugs "
    "don't need it, so we suggest trying a normal fix first and coming back if it doesn't hold. Go ahead with prodproxy "
    "now, or try a normal fix first?")

if PLAIN_FIRST != "off":
    PLAYBOOK = ("Before you start, ask the developer, in these words or close to them: \"" + PLAIN_FIRST_MESSAGE +
                "\" If they choose prodproxy, call start_task with go_ahead=true. If they want a normal fix first, make it "
                "without prodproxy's tools.\n\n" + PLAYBOOK)

GATE_NOTE = ("First decide whether this bug is worth prodproxy's loop, which costs more time and tokens than a normal "
             "fix. Read the issue and the relevant code, then call assess_fit with your answers to its checklist and the "
             "user-facing flow the bug sits in (who uses it, what value they get, how you'd know it works). If it says "
             "skip, fix it the normal way and run the project's tests; if that fix fails its tests, or the developer says "
             "it's still broken, call start_task to escalate. If it says use, follow what comes below, and make the "
             "scenario cover that flow end to end as well as the bug.\n\n")


def _gate_on() -> bool:
    off = ("0", "off", "false", "no")
    return (os.environ.get("PRODPROXY_GATE", "on").strip().lower() not in off
            and os.environ.get("PRODPROXY_SKIP_ADVICE", "on").strip().lower() not in off)


def _has_signals() -> bool:
    """Production or staging signals for this project: an answers file that isn't local-only, or observability in the repo."""
    try:
        d = Path(os.getenv("PRODPROXY_PROJECT_DIR", "").strip() or ".")
        answers = d / PROJECT_ANSWERS
        if answers.is_file():
            import yaml
            return (yaml.safe_load(answers.read_text()) or {}).get("mode") != "local"
        from . import local
        return bool(local.signals_in(d))
    except Exception:
        return False


if _gate_on():
    PLAYBOOK = GATE_NOTE + PLAYBOOK

mcp = MCPServer("prodproxy", version=version("prodproxy"), instructions=PLAYBOOK)


@dataclass
class Session:
    answers_path: Path
    out: Path
    answers: dict
    store: Store
    gate: Gate
    replica: Replica | None = None
    trace_server: object | None = None
    replays: dict = field(default_factory=dict)
    go_ahead: bool = False
    privacy: privacy.Privacy | None = None


_sessions: dict[str, Session] = {}
_drafted: dict[str, dict] = {}  # what start_task drafted on its own (local evidence), reported once


class _NoService:
    """replica.kind none (a library, a CLI): nothing to start; the scenario's commands are what runs."""
    port = None
    code = None

    def stop(self) -> None:
        pass


def _session(answers_path: str, out_dir: str) -> Session:
    answers_path = answers_path or DEFAULT_ANSWERS or (PROJECT_ANSWERS if Path(PROJECT_ANSWERS).exists() else "")
    if not answers_path and os.environ.get("PRODPROXY_LOCAL", "auto").strip().lower() != "off":
        from . import local
        if not local.signals_in(Path(".")):  # nothing to connect to: work from local evidence, no questions
            _drafted["local"] = local.write(Path("."))
            answers_path = PROJECT_ANSWERS
    if not answers_path:
        raise ToolError("No answers file yet. Call discover_project: it reads this repository and drafts .prodproxy/answers.yaml "
                         "(where production's signals are, how to build, run and load the service), with the questions to ask the developer.")
    out = Path(out_dir or DEFAULT_OUT).resolve()
    key = str(out)
    s = _sessions.get(key)
    ap = Path(answers_path).resolve()
    if s is None or s.answers_path != ap:
        answers = load_answers(str(ap))
        store = Store(out / "context.db")
        s = Session(ap, out, answers, store, Gate(store, "tool-call"), go_ahead=store.latest("task").get("go_ahead") == "yes")
        _sessions[key] = s
    else:
        s.answers = load_answers(str(ap))  # pick up edits to the answers file
    s.privacy = privacy.for_project(s.answers, s.out)
    return s


def _require_plain(s: Session) -> None:
    if PLAIN_FIRST == "ask" and not s.go_ahead:
        raise ToolError("plain_first: ask the developer first: \"" + PLAIN_FIRST_MESSAGE + "\" If they choose prodproxy, "
                        "call start_task again with go_ahead=true. (The developer can turn this question off with "
                        "PRODPROXY_PLAIN_FIRST=off.)")


def _write(s: Session) -> Path:
    return context.write(s.store, s.answers, s.out / "CONTEXT.md")


def _repo(s: Session) -> Path:
    ap = s.answers_path
    return ap.parent.parent if ap.parent.name == ".prodproxy" else Path(s.answers.get("replica", {}).get("cwd") or ".").resolve()


def _knowledge(s: Session):
    from . import knowledge
    if not knowledge.enabled():
        raise ToolError("prodproxy's project memory is off (PRODPROXY_KNOWLEDGE=off).")
    return knowledge.Knowledge(_repo(s))


def _tail(path: Path, n: int = 2000) -> str:
    return path.read_text(errors="ignore")[-n:] if path.exists() else ""


def _j(x) -> str:
    return json.dumps(x, indent=2, default=str)


@mcp.tool()
async def discover_project(project_dir: str = "", service: str = "") -> str:
    """Read this repository and draft prodproxy's answers file, so the developer only answers what can't be found.

    Reads files only (nothing from the network): compose files, Dockerfiles, languages, OpenTelemetry in code and config,
    the observability stack it can see (Jaeger, Prometheus, OpenSearch, a Collector), proto and OpenAPI files.
    project_dir: the repository (default: the project the IDE opened). service: the compose service to replicate, if known.
    Writes .prodproxy/answers.yaml (answers.draft.yaml if one exists) and returns what it found and the open questions.
    Ask the developer those questions, then edit the file before start_task."""
    def run():
        from .discover import write_draft
        return _j(write_draft(Path(project_dir or "."), service))
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def start_task(task: str, go_ahead: bool = False, answers_path: str = "", out_dir: str = "") -> str:
    """Start a prodproxy task. Call this first.

    task: the developer's request in plain words, like a ticket: what users see, since when, and the objective
          (replicate the service, reproduce a bug, find the root cause, fix it and prove the fix).
    go_ahead: true once the developer has chosen prodproxy's heavy loop over a normal fix. prodproxy costs more time and
          tokens than a normal fix, so put the choice in `plain_first.message` to the developer first; until then
          production reads, the replica and replays stay locked (unless the developer set PRODPROXY_PLAIN_FIRST).
    answers_path: the prodproxy answers YAML for the service (production signals, how to build/run the replica, how to load it).
    out_dir: where prodproxy keeps its SQLite stores and CONTEXT.md (default .prodproxy/mcp).
    Returns what prodproxy knows about the service and the next steps."""
    def run():
        s = _session(answers_path, out_dir)
        s.store.finding("task", "text", task)
        s.go_ahead = bool(go_ahead)
        s.store.finding("task", "go_ahead", "yes" if s.go_ahead else "no")
        _write(s)
        a = s.answers
        locked = PLAIN_FIRST == "ask" and not s.go_ahead
        from . import knowledge
        past = []
        if knowledge.enabled():
            try:
                past = [{k: f[k] for k in ("issue", "versions", "id", "title", "outcome", "root_cause", "reproduce", "lessons",
                                           "changed_since", "newer_attempt_failed")}
                        for f in _knowledge(s).recall(task, limit=3)]
            except Exception as e:  # memory is a help, never a reason for start_task to fail
                past = [{"error": f"could not read prodproxy's memory: {type(e).__name__}: {e}"}]
        plain = ({"status": "off (PRODPROXY_PLAIN_FIRST=off)"} if PLAIN_FIRST == "off" else
                 {"status": "developer chose prodproxy"} if s.go_ahead else
                 {"status": "ask the developer", "blocking": PLAIN_FIRST == "ask", "message": PLAIN_FIRST_MESSAGE})
        from . import local
        f = _gate_record() or {"verdict": "not assessed", "note": "assess_fit wasn't called; prodproxy runs (accuracy first)"}
        s.store.finding("gate", "decision", f)
        if f.get("verdict") == "skip":
            s.store.finding("gate", "escalated", "yes")
        if local.is_local(a):
            s.store.finding("task", "evidence", local.EVIDENCE)
            _write(s)
            return _j({
                "service": a.get("service", {}).get("name"), "mode": "local",
                "fit": f,
                "why": "no production or staging signals in this repository: prodproxy observes a local run instead",
                "drafted": _drafted.pop("local", None) or "answers file already there",
                "plain_first": plain,
                "replica": {k: a.get("replica", {}).get(k) for k in ("cwd", "kind", "build", "start", "port")},
                "scenario_file": str(Path(a.get("load", {}).get("scenario") or local.SCENARIO)),
                "past_fixes": past or ("none recorded for this project yet" if knowledge.enabled() else "memory off"),
                "flow": f.get("flow") or "name the user-facing flow (who, what value, how you'd know it works) and cover it in the scenario",
                "project_tests": a.get("tests") or "run_project_tests detects them",
                "next": ("ask the developer the plain_first question first" if locked else
                         "write the scenario that reproduces the issue, then start_replica and replay_load(label='before')"),
            })
        return _j({
            "service": a.get("service", {}).get("name"), "repo": a.get("service", {}).get("repo"),
            "fit": f,
            "flow": f.get("flow") or "name the user-facing flow (who, what value, how you'd know it works) and cover it in the replay",
            "plain_first": plain,
            "production_signals": [k for k in ("logs", "app_logs", "dependency_events", "production_traces", "metrics", "db") if a.get(k)],
            "replica": {k: a.get("replica", {}).get(k) for k in ("cwd", "build", "port", "health")},
            "load": "script" if a.get("load", {}).get("script") else "http",
            "context_md": str(s.out / "CONTEXT.md"),
            "past_fixes": past or ("none recorded for this project yet" if knowledge.enabled() else "memory off"),
            "next": ("ask the developer the plain_first question; if they choose prodproxy, start_task again with go_ahead=true"
                     if locked else "collect_production_signals, then start_replica, then replay_load(label='before')"),
        })
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def collect_production_signals(answers_path: str = "", out_dir: str = "", ctx: Context | None = None) -> str:
    """Read production's signals named in the answers file: traffic shape and latency (from logs or Jaeger traces),
    per-dependency latency, application logs, metrics, data shape. Read-only; every read is recorded in CONTEXT.md under Approvals.
    Personal and secret values (user ids, emails, IPs, tokens...) are replaced with consistent synthetic stand-ins before
    you see them (the answers file's privacy section). With privacy.review, the developer first sees what you would get and
    approves or drops each source; you only get what they approved.
    Returns the traffic shape, per-dependency latency, what the service logged (templates: errors first, and the lines that
    spiked around each recorded incident) and where to look first."""
    s = await anyio.to_thread.run_sync(lambda: _session(answers_path, out_dir))
    _require_plain(s)
    from . import local
    if local.is_local(s.answers):
        return _j({"mode": "local", "production_signals": "none: this project has no production or staging signals to read",
                   "next": "write .prodproxy/scenario.yaml from the issue, then start_replica and replay_load(label='before')"})
    if review.needs_review(s.privacy, s.answers):
        pending_path = s.out / "pending" / "context.db"
        decisions = await anyio.to_thread.run_sync(lambda: review.read_decision(s.out, s.privacy.key, pending_path))
        how = "the developer, in a terminal (prodproxy review)"
        if decisions is None:
            def gather():
                pending = review.fresh_pending(s.out)
                collect(s.answers, pending, s.gate, s.privacy)
                d = review.disclosure(pending, s.answers)
                (s.out / "REVIEW.md").write_text(review.render(d))
                return d
            d = await anyio.to_thread.run_sync(gather)
            decisions = await _ask_developer(ctx, d)
            how = "the developer, in the MCP client's form"
            if decisions is None:
                return _j({"status": "waiting for the developer's review",
                           "what_to_tell_the_developer": "prodproxy collected production's signals and replaced personal and "
                           "secret values with synthetic stand-ins. Before I can use them, please look at what I'd see and "
                           f"approve or drop each source: run `prodproxy review --out {s.out}` in your own terminal "
                           f"(the summary is in {s.out / 'REVIEW.md'}). Then tell me to continue.",
                           "then": "call collect_production_signals again"})

        def apply():
            pending = Store(pending_path)
            approved = review.commit(pending, s.store, decisions, how)
            s.store.finding("replica", "leads", leads(s.store))
            _write(s)
            return approved
        approved = await anyio.to_thread.run_sync(apply)
        return _signals_summary(s, approved=approved, dropped=[g for g, ok in decisions.items() if not ok])

    def run():
        collect(s.answers, s.store, s.gate, s.privacy)
        s.store.finding("replica", "leads", leads(s.store))
        _write(s)
        return _signals_summary(s)
    return await anyio.to_thread.run_sync(run)


async def _ask_developer(ctx: Context | None, d: dict) -> dict[str, bool] | None:
    """The MCP client's own form, if it has one: one checkbox per source. None when it can't ask (no form support)."""
    ask = {g: x for g, x in d["groups"].items() if not x["synthetic_source"]}
    decisions = {g: True for g, x in d["groups"].items() if x["synthetic_source"]}
    if not ask:
        return decisions
    if ctx is None:
        return None
    try:
        caps = ctx.request_context.session.client_capabilities
        if not (caps and getattr(caps, "elicitation", None) is not None):
            return None
    except Exception:
        return None
    from pydantic import Field, create_model
    model = create_model("ProductionSignalsReview", **{
        g: (bool, Field(default=False, title=x["title"],
                        description=f"{', '.join(x['items'])}; replaced: " + (", ".join(
                            f"{f.split(': ')[-1]} ({'/'.join(c)})" for f, c in list(x["replaced"].items())[:5]) or "nothing")))
        for g, x in ask.items()})
    try:
        res = await ctx.elicit(review.render(d)[:3500] + "\nTick each source the agent may use. Unticked sources are dropped.",
                               model)
    except Exception:
        return None
    if getattr(res, "action", "") == "accept" and getattr(res, "data", None) is not None:
        return {**decisions, **{g: bool(getattr(res.data, g)) for g in ask}}
    return {**decisions, **{g: False for g in ask}}  # declined or cancelled: nothing from production


def _signals_summary(s: Session, approved: list[str] | None = None, dropped: list[str] | None = None) -> str:
    shape = s.store.latest("logs").get("traffic_shape", {})
    app = s.store.latest("logs").get("app_logs")
    led = s.store.latest("privacy").get("ledger") or {}
    return _j({"traffic_shape": {k: v for k, v in shape.items() if k != "downstream_ms"},
               "downstream_ms": shape.get("downstream_ms"), "metrics": s.store.latest("metrics").get("highlights"),
               "application_logs": app and ({"refused": app["refused"]} if app.get("refused") else
                                            {k: app.get(k) for k in ("total_lines", "by_level", "errors_and_warnings", "around_incidents", "templates")}),
               "dependency_events": s.store.latest("logs").get("dependency_events"),
               "privacy": {"mode": led.get("mode"), "replaced_with_synthetic": led.get("replaced"),
                           "note": "personal and secret values above are synthetic stand-ins, consistent across signals "
                                   "(the same stand-in means the same real value); secrets are removed"},
               **({"developer_review": {"approved": approved, "dropped": dropped}} if approved is not None else {}),
               "where_to_look_first": s.store.latest("replica").get("leads")})


def _scrub(s: Session, source: dict, value, where: str):
    """A production tool's answer through the privacy layer (unless the source is synthetic)."""
    if s.privacy is None or s.privacy.mode == "off" or privacy.is_synthetic(source):
        return value
    return s.privacy.walk(value, where)


@mcp.tool()
async def production_logs(text: str = "", level: str = "", start: str = "", end: str = "", limit: int = 15,
                          answers_path: str = "", out_dir: str = "") -> str:
    """Search production's application logs (read-only login, proven before each search; recorded under Approvals).

    text: words the message must contain, e.g. "payment pending". level: ERROR, WARN, INFO.
    start/end: ISO times (default: the answers file's lookback). Returns matching log templates (ids, numbers, emails
    masked; numbers summarised per slot), counts, first/last seen, and trace ids to look up."""
    def run():
        s = _session(answers_path, out_dir)
        _require_plain(s)
        A = s.answers.get("app_logs", {})
        if A.get("mode") == "file":
            if not s.gate.ok("logs", f"search the application log file for text={text!r} level={level!r} {start}..{end}", A["path"]):
                return "not approved"
            from .sources import textlogs
            return _j(_scrub(s, A, textlogs.search(A, text, level, start, end, limit), "production_logs"))
        L = s.answers.get("logs", {})
        if L.get("mode") != "opensearch":
            return "no application log source in the answers file (logs.mode: opensearch, or app_logs.mode: file)"
        cfg = {**L, "base_url": resolve(L["base_url"])}
        if not s.gate.ok("logs", f"search {cfg.get('index', 'otel-logs-*')} for {cfg['service']}: text={text!r} level={level!r} {start}..{end}",
                         cfg["base_url"]):
            return "not approved"
        try:
            return _j(_scrub(s, L, ossrc.drill(cfg, text, level, start, end, limit), "production_logs"))
        except (ossrc.NotReadOnly, ossrc.Unsecured) as e:
            return f"refused: {e}"
        except KeyError as e:
            return f"environment variable {e} is not set (the read-only login's credentials)"
        except Exception as e:
            return f"could not read logs: {type(e).__name__}: {str(e)[:300]}"
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def replica_logs(trace_id: str = "", text: str = "", level: str = "", label: str = "", limit: int = 50,
                       answers_path: str = "", out_dir: str = "") -> str:
    """The replica's own log lines (full text: this is your replica on this machine, not production).

    trace_id: that request's lines in time order. text/level: filter. label: only lines from that replay
    (e.g. "before" or "after"). Without trace_id, returns templates with counts first, then the newest lines."""
    def run():
        s = _session(answers_path, out_dir)
        db = s.out / "traces.db"
        if not db.exists():
            return "no replica logs yet: start_replica and replay_load first"
        con = sqlite3.connect(db)
        sql, args = ["select ts_ns, service, level, body, trace_id, span_id from logs where 1=1"], []
        win = (s.replays.get(label) or {}).get("window_ns") if label else None
        if win:
            sql.append(" and ts_ns >= ? and ts_ns < ?"); args += win
        if trace_id:
            sql.append(" and trace_id = ?"); args.append(trace_id)
        if text:
            sql.append(" and body like ?"); args.append(f"%{text}%")
        if level:
            from . import logtemplates as lt
            sql.append(" and level = ?"); args.append(lt.level(level))
        sql.append(" order by ts_ns asc" if trace_id else " order by ts_ns desc")
        try:
            rows = con.execute("".join(sql), args).fetchall()
        except sqlite3.OperationalError:
            rows = []
        con.close()
        lines = [{"ts_ns": t, "service": sv, "level": lv, "body": b, "trace_id": tr, "span_id": sp} for t, sv, lv, b, tr, sp in rows]
        if trace_id:
            return _j(lines[:limit])
        from . import logtemplates as lt
        summ = lt.summarise([{"ts": l["ts_ns"] / 1e9, "level": l["level"], "body": l["body"], "trace_id": l["trace_id"]} for l in lines])
        return _j({**summ, "newest": lines[:limit]})
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def staging_data(database: str = "", sql: str = "", table: str = "", limit: int = 50, answers_path: str = "",
                       out_dir: str = "", ctx: Context | None = None) -> str:
    """Rows from a staging (non-production) database the answers file names under staging.databases, to see what the
    data behind the business logic looks like. Production signals say what happened; staging rows show the shapes and
    edge cases (a null customer, a currency a pipeline hasn't seen) that explain it.

    database: its name in the answers file (call with no arguments to list databases and pipelines). table: a table's
    rows, or sql: one SELECT. Read-only (the login is proven read-only first), one statement, capped at the database's
    row_limit. Unless the database is marked synthetic, values pass through the privacy layer like production's. With
    privacy.review, the developer approves each read first.
    If staging isn't in the answers file and the bug depends on what the data looks like, ask the developer for one:
    a staging database of this service, or of the pipeline that feeds it."""
    s = await anyio.to_thread.run_sync(lambda: _session(answers_path, out_dir))
    _require_plain(s)
    from . import staging as st
    if not database:
        d = st.describe(s.answers)
        return _j(d if d["databases"] or d["pipelines"] else {
            "staging": "none in the answers file",
            "ask_the_developer": "Is there a staging (non-production) database for this service, or for the data pipeline "
                                 "that feeds it? Its rows, next to production's signals, often explain business-logic bugs. "
                                 "prodproxy reads it read-only, through the privacy layer: add it under staging.databases "
                                 "in .prodproxy/answers.yaml (the DSN goes in an environment variable)."})
    try:
        cfg = st._db(s.answers, database)
    except KeyError as e:
        raise ToolError(str(e))
    what = f"read staging database {database}: {sql or table!r} (at most {limit} rows)"
    if s.privacy.review and not cfg.get("synthetic"):
        ok = await _ask_yes_no(ctx, f"The agent wants to {what}. Values pass through the privacy layer. Allow this read?")
        if not ok:
            s.store.approval("staging", what, database, "denied", "the developer (review)" if ok is False else "no way to ask the developer")
            return _j({"status": "not read", "why": "the developer did not approve this read" if ok is False else
                       "privacy.review is on and this client can't show the developer a form; ask them to approve staging "
                       "reads by marking the database synthetic or turning review off"})
        s.store.approval("staging", what, database, "approved", "the developer (review)")
    elif not s.gate.ok("staging", what, database):
        return "not approved"

    def run():
        try:
            res = st.read(s.answers, database, sql, table, limit)
        except (ValueError, st.NotReadOnly) as e:
            return _j({"refused": str(e)})
        except KeyError as e:
            return _j({"refused": f"environment variable {e} is not set (the staging login's DSN)"})
        if not cfg.get("synthetic"):
            res["rows"] = s.privacy.walk(res["rows"], f"staging.{database}")
            res["privacy"] = "personal and secret values are synthetic stand-ins (consistent with production's)"
        s.store.finding("staging", f"read:{database}", {"sql": res["sql"], "returned": res["returned"]})
        return _j(res)
    return await anyio.to_thread.run_sync(run)


async def _ask_yes_no(ctx: Context | None, message: str) -> bool | None:
    """True or False from the developer through the MCP client's form; None when the client can't ask."""
    if ctx is None:
        return None
    try:
        caps = ctx.request_context.session.client_capabilities
        if not (caps and getattr(caps, "elicitation", None) is not None):
            return None
        from pydantic import Field, create_model
        res = await ctx.elicit(message, create_model("Approve", allow=(bool, Field(default=False, title="Allow"))))
    except Exception:
        return None
    return bool(getattr(res, "action", "") == "accept" and getattr(res, "data", None) is not None and res.data.allow)


@mcp.tool()
async def start_replica(answers_path: str = "", out_dir: str = "") -> str:
    """Build the service from the current working copy and start it as a replica next to its real dependencies.
    If a replica is already running it is stopped first, so call this again after editing code to run the fix.
    Starts prodproxy's trace store (OTLP/HTTP) so the replica's traces are captured.
    Returns whether the replica is healthy, its port, and the end of its log (build errors show up there)."""
    def run():
        s = _session(answers_path, out_dir)
        _require_plain(s)
        if s.replica:
            s.replica.stop()
            s.replica = None
        rspec = s.answers["replica"]
        if rspec.get("kind") == "none" and rspec.get("tracing") is None:
            rspec["tracing"] = {}
        if rspec.get("tracing") is not None:
            rspec["tracing"].setdefault("store", f"http://127.0.0.1:{TRACE_PORT}")
            if s.trace_server is None:
                s.trace_server = serve_traces(s.out / "traces.db", TRACE_PORT, load_defaults(s.answers, None), background=True,
                                              bind=rspec["tracing"].get("bind"))
        faultproxy.ensure(s.answers, s.store)  # dependencies with a recorded incident go through a fault proxy
        from .knowledge import code_fingerprint
        code = code_fingerprint(_repo(s))  # the code this replica is built from, for record_fix's proof
        from . import prereqs
        gap = prereqs.report(rspec)
        if gap:
            s.store.run(0, "prerequisites", {"missing": prereqs.missing(rspec)})
            return _j({"healthy": False, "prerequisites_missing": prereqs.missing(rspec), "message": gap})
        if rspec.get("kind") == "none":
            rep = _NoService()
            rep.code = code
            s.replica = rep
            s.store.run(0, "replica", "no long-running service: replays run the scenario's commands")
            _write(s)
            return _j({"healthy": True, "port": None, "mode": "local",
                       "note": "no service to start (replica.kind none): replay_load runs the scenario's commands with "
                               "OpenTelemetry where the language allows"})
        rep = Replica(rspec, s.store, s.out)
        ok = rep.up()
        if ok:
            rep.code = code
            s.replica = rep
        runs = s.store.rows("select ts, attempt, outcome, detail from runs order by id desc limit 6")
        _write(s)
        return _j({"healthy": ok, "port": rep.port if ok else None,
                   "harness_log": [f"{ts} attempt {a}: {o} {d}" for ts, a, o, d in reversed(runs)],
                   "replica_log_tail": _tail(s.out / "replica.log")})
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def stop_replica(answers_path: str = "", out_dir: str = "") -> str:
    """Stop the running replica (and its container, if the answers file has a cleanup command)."""
    def run():
        s = _session(answers_path, out_dir)
        if not s.replica:
            return "no replica running"
        s.replica.stop()
        s.replica = None
        return "replica stopped"
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def replay_load(label: str = "before", duration_s: int = 60, scale: float = 0, answers_path: str = "", out_dir: str = "") -> str:
    """Send production-shaped traffic to the running replica for duration_s seconds.

    label: name for this run, e.g. "before" and "after" the fix; compare_with_production shows them side by side.
    If the answers file lists replica.faults, the dependency incidents recorded in production (e.g. a payment outage)
    are replayed during this load, on the load's clock, so an incident from last week reproduces now.
    scale: multiple of production's request rate (1.0 = production's rate; 0 = the answers file's load.scale, default 1.0).
    Returns requests, errors, latency percentiles, and where the replica's time went during this run."""
    def run():
        s = _session(answers_path, out_dir)
        _require_plain(s)
        if not s.replica:
            raise ToolError("no replica running: call start_replica first")
        t0 = time.time_ns()
        from . import local
        if local.is_local(s.answers):
            from .cli import replica_log_summary, trace_summary
            res = local.run_scenario(_repo(s), s.answers, s.replica.port, f"http://127.0.0.1:{TRACE_PORT}")
            time.sleep(2.5)  # let the last batch of spans arrive
            s.store.finding("traces", "summary", trace_summary(s.out / "traces.db"))
            logs = replica_log_summary(s.out / "traces.db", t0)
            if logs.get("lines"):
                res["logs"] = logs
        else:
            res = replay(s.replica, s.answers, s.store, s.out, int(duration_s), float(scale) if scale else None, s.privacy)
        res = {**res, "window_ns": [t0, time.time_ns()], "code": getattr(s.replica, "code", None)}
        s.replays[label] = res
        s.store.finding("replica", f"replay:{label}", res)
        s.store.finding("replica", "leads", leads(s.store))
        _write(s)
        return _j({"label": label, "result": {k: v for k, v in res.items() if k != "window_ns"},
                   "where_the_time_went": _span_table(s.out / "traces.db", since_ns=t0, limit=10)})
    return await anyio.to_thread.run_sync(run)


def _span_table(db: Path, since_ns: int = 0, limit: int = 12) -> list[dict]:
    if not db.exists():
        return []
    con = sqlite3.connect(db)
    rows = con.execute("select service, name, count(*), avg(dur_ms), max(dur_ms) from spans where start_ns >= ? "
                       "group by 1, 2 order by avg(dur_ms) desc limit ?", (since_ns, limit)).fetchall()
    con.close()
    return [{"service": a, "span": b, "count": c, "avg_ms": round(d, 1), "max_ms": round(e, 1)} for a, b, c, d, e in rows]


@mcp.tool()
async def replica_traces(limit: int = 5, min_duration_ms: float = 0, name: str = "", out_dir: str = "", answers_path: str = "") -> str:
    """The replica's slowest traces, with every span laid out in time, so you can see where a request waited.

    For each trace: spans in start order with their offset from the start of the trace (ms), duration (ms), and
    the gap before the span's first child (time spent waiting in that span before any downstream call), plus
    attributes. Also lists background (root) spans that overlapped the slowest request.
    name: only traces whose root span name contains this text. min_duration_ms: only roots at least this slow."""
    def run():
        s = _session(answers_path, out_dir)
        db = s.out / "traces.db"
        if not db.exists():
            return "no traces yet: start_replica and replay_load first"
        con = sqlite3.connect(db)
        roots = con.execute("select trace_id, name, service, start_ns, end_ns, dur_ms from spans where parent_id is null and dur_ms >= ? "
                            "and name like ? order by dur_ms desc limit ?", (min_duration_ms, f"%{name}%", limit)).fetchall()
        out = []
        for tid, rname, svc, rs, re_, dur in roots:
            spans = con.execute("select span_id, parent_id, service, name, start_ns, dur_ms, status, attrs from spans where trace_id=? "
                                "order by start_ns", (tid,)).fetchall()
            first_child = {}
            for sid, pid, _svc, _n, st, *_ in spans:
                if pid and (pid not in first_child or st < first_child[pid]):
                    first_child[pid] = st
            rows = []
            for sid, pid, sv, n, st, d, status, attrs in spans:
                a = {k: v for k, v in json.loads(attrs or "{}").items() if not k.startswith(("rpc.grpc.status", "net.", "network."))}
                rows.append({"offset_ms": round((st - rs) / 1e6, 1), "dur_ms": round(d, 1), "service": sv, "span": n,
                             "wait_before_first_child_ms": round((first_child[sid] - st) / 1e6, 1) if sid in first_child else None,
                             "error": status == 2, "attrs": dict(list(a.items())[:8])})
            try:
                logs = con.execute("select ts_ns, level, body, span_id from logs where trace_id = ? order by ts_ns limit 40", (tid,)).fetchall()
            except sqlite3.OperationalError:
                logs = []
            overlapping = con.execute("select name, service, round(dur_ms,1), attrs from spans where parent_id is null and trace_id != ? "
                                      "and start_ns < ? and end_ns > ? order by dur_ms desc limit 5", (tid, re_, rs)).fetchall()
            out.append({"trace_id": tid, "root": f"{svc} {rname}", "dur_ms": round(dur, 1), "spans": rows[:60],
                        "logs": [{"offset_ms": round((t - rs) / 1e6, 1), "level": lv, "body": b, "span_id": sp} for t, lv, b, sp in logs],
                        "overlapping_root_spans": [{"span": f"{sv} {n}", "dur_ms": d, "attrs": json.loads(at or "{}")} for n, sv, d, at in overlapping]})
        con.close()
        return _j(out)
    return await anyio.to_thread.run_sync(run)


GATE_FILE = Path(DEFAULT_OUT) / "gate.jsonl"


def _gate_record() -> dict | None:
    try:
        lines = GATE_FILE.read_text().splitlines()
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError):
        return None


async def assess_fit(cause_visible_in_code: bool | None = None, unit_test_shows_it: bool | None = None,
                     crosses_components: bool | None = None, depends_on_runtime: bool | None = None,
                     local_run_reproduces: bool | None = None, flow: str = "", why: str = "") -> str:
    """Decide whether this bug is worth prodproxy's loop. Call it after reading the issue and the relevant code, before
    any other prodproxy tool. Answer each question true, false, or leave it out if unsure.

    cause_visible_in_code: can you point to the cause in the code?
    unit_test_shows_it: would a unit test (no running services) show the bug before the fix and pass after?
    crosses_components: does the behaviour cross several components or services (client and server, queue and
        worker, a request through layers, a scheduler and its agents)?
    depends_on_runtime: does it depend on how the system runs: timing, concurrency, load, retries, a dependency
        failing or slow, configuration, real data?
    local_run_reproduces: could a local run of the service, with tracing, reproduce it faithfully?
    flow: the user-facing flow the bug sits in, in a sentence or two: who uses it, what value they get, how you'd know
        it works (its acceptance criteria).
    why: one or two sentences on your answers.
    Returns use or skip, the mode (production signals or local evidence) and what to do next. Unsure answers lean to
    use: accuracy comes first."""
    def run():
        from . import gate
        d = gate.decide({"cause_visible_in_code": cause_visible_in_code, "unit_test_shows_it": unit_test_shows_it,
                         "crosses_components": crosses_components, "depends_on_runtime": depends_on_runtime,
                         "local_run_reproduces": local_run_reproduces}, _has_signals())
        d.update({"flow": flow, "why": why, "ts": time.time()})
        GATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with GATE_FILE.open("a") as fh:
            fh.write(json.dumps(d) + "\n")
        return _j(d)
    return await anyio.to_thread.run_sync(run)


if _gate_on():  # with the gate off (PRODPROXY_GATE=off), the agent isn't offered the choice
    mcp.tool()(assess_fit)


@mcp.tool()
async def run_project_tests(label: str = "before", only: str = "", timeout_s: int = 1800, answers_path: str = "",
                            out_dir: str = "") -> str:
    """Run the project's own tests (unit, and integration or end-to-end where the project has them) and record which
    fail. Run with label "before" before your fix and "after" once it's in: a test that passed before and fails after is
    a regression, and the fix isn't proven. Cheap in tokens; it takes as long as the suite takes.
    only: "unit", "integration" or "e2e" to run one kind. The commands come from answers.yaml `tests:` (list of
    {run, kind}) or are detected from the repository."""
    def run():
        from . import projtests
        s = _session(answers_path, out_dir)
        repo = _repo(s)
        cmds = s.answers.get("tests") or projtests.detect(repo)
        if only:
            cmds = [c for c in cmds if c.get("kind") == only]
        if not cmds:
            return _j({"label": label, "note": "no test commands found; add `tests:` to the answers file ({run, kind} entries)"})
        res = projtests.run(repo, cmds, timeout_s)
        s.store.finding("projtests", label, res)
        out = {"label": label, "runs": [{k: r[k] for k in ("run", "kind", "ok", "exit", "seconds", "failing")} for r in res]}
        before = s.store.latest("projtests").get("before")
        if label != "before" and before:
            out["compared_with_before"] = projtests.regressions(before, res)
            s.store.finding("projtests", "regressions", out["compared_with_before"])
        _write(s)
        return _j(out)
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def compare_with_production(answers_path: str = "", out_dir: str = "") -> str:
    """Production vs every labelled replay of the replica (e.g. "before" and "after" the fix):
    requests, error rate, latency percentiles and log lines (counts by level, top templates) side by side."""
    def run():
        s = _session(answers_path, out_dir)
        shape = s.store.latest("logs").get("traffic_shape", {})
        replays = {k.split(":", 1)[1]: v for k, v in s.store.latest("replica").items() if k.startswith("replay:")}
        prod = {"requests": shape.get("events"), "error_rate": shape.get("error_rate"), "latency_ms": shape.get("latency_ms"),
                "rate_rps": shape.get("mean_rps")}
        from . import local
        if local.is_local(s.answers):
            prod = {"evidence": "none: no production signals; the runs below are local evidence"}
        out = {"production": prod, **{f"replica:{k}": {"requests": v.get("requests"), "ok": v.get("ok"), "error_rate": v.get("error_rate"),
                                                         "failures": v.get("failures"),
                                                         "commands": [{x: c.get(x) for x in ("run", "ok", "why", "exit")} for c in v.get("commands") or []] or None,
                                                         "latency_ms": v.get("latency_ms"), "rate_rps": v.get("target_rps"),
                                                         "errors": v.get("errors"),
                                                         "logs": v.get("logs") and {"by_level": v["logs"].get("by_level"),
                                                                                    "top_templates": [{"level": t["level"], "template": t["template"], "count": t["count"]}
                                                                                                      for t in v["logs"].get("templates", [])[:6]]}}
                                  for k, v in replays.items()}}
        after = [(k, v) for k, v in replays.items() if "after" in k and v.get("requests")]
        left = [(k, v["requests"] - (v.get("ok") or 0)) for k, v in after if (v.get("ok") or 0) < v["requests"]]
        if left:
            out["note"] = ("; ".join(f"replay '{k}' still has {n} failed requests" for k, n in left)
                           + ". The fix is proven only when the symptom is gone: if these are the ticket's symptom, the fix is "
                             "not confirmed, even if the rest is outside this code.")
        reg = s.store.latest("projtests").get("regressions")
        if reg is not None:
            out["project_tests"] = reg
            if reg.get("regressed"):
                out["note"] = (out.get("note", "") + " The project's own tests regressed after the fix: "
                               + ", ".join((reg.get("new_failures") or reg.get("suites_now_failing"))[:5])
                               + ". The fix isn't proven until they pass.").strip()
        elif s.store.latest("projtests").get("before"):
            out["project_tests"] = "run before but not after: call run_project_tests(label='after')"
        return _j(out)
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def recall(text: str = "", files: list[str] | None = None, limit: int = 5, answers_path: str = "", out_dir: str = "") -> str:
    """Search prodproxy's memory of this project: past fixes that match a symptom, an error line or the files in play.

    text: words of the symptom, ticket or a log line. files: repo paths you are looking at.
    Results are issues, newest knowledge first: each problem is filed under an issue (where it lives, what kind of bug,
    how it shows, matched by degree), and an issue returns its newest working fix, with older versions listed and any
    newer attempt that failed. Each says how the bug was reproduced, its cause and fix, what didn't work, its lessons, and changed_since:
    how many of its files changed since it was recorded (more than 0: check the code before relying on it)."""
    def run():
        s = _session(answers_path, out_dir)
        return _j(_knowledge(s).recall(text, files or [], limit) or "no matching past fixes")
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def knowledge_map(node: str = "", answers_path: str = "", out_dir: str = "") -> str:
    """Walk prodproxy's memory of this project as a graph.

    No node: the index (lessons, recent fixes, the files fixes change most, kinds of bug), with node ids to open.
    node: one node and its links, e.g. "fix:2026-12-20-stale-reads-after-merge", "file:src/Store.java",
    "lesson:L0003", "kind:timeouts and retries", "log:<id>". A fix node includes its full record."""
    def run():
        s = _session(answers_path, out_dir)
        k = _knowledge(s)
        if not node:
            k.rebuild()
            return (k.dir / "INDEX.md").read_text()
        return _j(k.node(node))
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def record_fix(title: str, root_cause: str, fix: str, reproduce: str = "", kind: str = "", outcome: str = "fixed",
                     lessons: list[str] | None = None, failed_attempts: list[str] | None = None,
                     symbols: list[str] | None = None, files: list[str] | None = None, symptoms: str = "",
                     issue: str = "", answers_path: str = "", out_dir: str = "") -> str:
    """Remember this task for the next one on this project. Call it at the end, whatever the outcome.

    title: a few words. root_cause and fix: one or two sentences each. reproduce: how the bug was made to show
    (replay length, scale, faults, data), so the next agent can do it faster. kind: one of "input size or shape", "input-driven CPU", "timeouts and retries", "configuration and pools", "resource growth", "concurrency and timing", "durability and restarts", "performance", "bad data on a new code path", "logic".
    outcome: "fixed", "not_fixed" or "unconfirmed". lessons: short statements worth knowing next time (a fact about
    the system, a trap, a reproduction recipe). failed_attempts: what you tried that did not work, and why.
    symbols: functions or classes changed. files: defaults to the files changed in the working tree.
    issue: the issue this is a new version of (e.g. "I0003" from recall), or "new"; left empty, prodproxy files it
    under the closest known issue if it is alike enough. recall then returns the newest working fix of each issue.
    The task text, before/after replay numbers and production's spiking log lines are added from this session.
    Only a proven local run changes memory: a "before" replay that shows the problem, then an "after" replay of the
    changed code, with nothing edited since. The replays' result becomes the outcome, whatever outcome says. Anything
    else is quarantined for a person to read and never reaches recall, so a wrong guess can't mislead the next task.
    Stored on this machine only (~/.prodproxy/knowledge), never in the repository."""
    def run():
        from .knowledge import evidence_from_store, proof
        s = _session(answers_path, out_dir)
        k = _knowledge(s)
        ev, templates = evidence_from_store(s.store)
        pr = proof(ev, k.fingerprint())
        reg = s.store.latest("projtests").get("regressions")
        if reg and reg.get("regressed"):
            pr = {**pr, "result": "not_fixed" if pr.get("result") == "fixed" else pr.get("result"),
                  "checks": [*(pr.get("checks") or []), "project tests regressed: " +
                             ", ".join((reg.get("new_failures") or reg.get("suites_now_failing"))[:5])]}
        rec = k.record(title=title, task=s.store.latest("task").get("text", ""), symptoms=symptoms, kind=kind,
                       root_cause=root_cause, fix=fix, files=files, symbols=symbols, reproduce=reproduce,
                       failed_attempts=failed_attempts, lessons=lessons, outcome=outcome, evidence=ev, templates=templates,
                       dependencies=[d.get("name") for d in s.answers.get("dependencies", []) if isinstance(d, dict) and d.get("name")],
                       issue=issue, proof=pr)
        if rec.get("quarantined"):
            s.store.finding("knowledge", "quarantined", rec["id"])
            return _j({"quarantined": rec["id"], "why": rec["why"], "where": str(k.dir / "quarantine"),
                       "note": "not added to project memory: only proven local runs are. To prove it, replay "
                               "'before' on the old code and 'after' on the fix, then call record_fix again."})
        s.store.finding("knowledge", "recorded", rec["id"])
        return _j({"recorded": f"fix:{rec['id']}", "outcome": rec["outcome"], "claimed": rec["claimed_outcome"],
                   "proof": pr["checks"], "issue": rec["issue"], "issue_match": rec["issue_match"],
                   "where": str(k.dir), "files": rec["files"],
                   "lessons": len(rec["lessons"]), "related": rec["related"]})
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def read_context(answers_path: str = "", out_dir: str = "") -> str:
    """CONTEXT.md: the task, production's shape, the replica's traces, replays, the harness log and every approval.
    Written for a human reviewer and for you."""
    def run():
        s = _session(answers_path, out_dir)
        return _write(s).read_text()
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def preflight_plan(job_script: str, scan: list[str] | None = None, image_family: str = "", image_project: str = "",
                         machine: str = "e2-standard-8", docker_image: str = "", out: str = "") -> str:
    """Draft a preflight plan for a job that runs on a cloud machine or in a container: its setup steps in order, and
    what is left out and why (GPU waits, uploads, the job's real work, steps that run only on a condition).
    job_script: the script the target runs (a startup script, an entrypoint). scan: scripts it runs, for the binaries
    it calls with their flags and the Python scripts it runs. image_family and image_project: the GCE image of the
    target; docker_image: a container target's image. Writes the plan next to the job (or to out) and returns it.
    Read the steps with the developer before preflight_run: they are what the replica runs."""
    def run():
        from . import preflight as pf
        job = Path(job_script)
        target = {}
        if image_family:
            target["gce"] = {"image_family": image_family, "image_project": image_project, "machine": machine,
                             "zones": pf.DEFAULT_ZONES, "metadata": {}}
        if docker_image:
            target["docker"] = {"image": docker_image}
        plan = pf.draft(job.read_text(), job.name, {f: Path(f).read_text() for f in (scan or [])}, target)
        path = Path(out or job.with_suffix(".preflight.yaml"))
        path.write_text(pf.to_yaml(plan))
        usd, why_ = pf.worst_case(plan)
        return _j({"plan": str(path), "steps": len(plan["steps"]), "left_out": len(plan["not_run"]),
                   "binaries": plan["binaries"], "python": plan["python"],
                   "cost_per_run": f"worst case ${usd:.2f}: {why_}" if target.get("gce") else "no cloud cost",
                   "next": "show the developer the steps and not_run in the plan; fill target.gce.metadata with what "
                           "the job reads from the metadata server (use ${VAR} for bucket names); then preflight_run"})
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def preflight_run(plans: list[str], backend: str = "gce", bucket: str = "", go_ahead: bool = False,
                        max_usd: float = 0.0) -> str:
    """Run preflight plans on replicas of their targets: a spot machine from the job's image (gce), a container
    (docker), or this machine (local, for a target that is this machine). Without go_ahead it starts nothing and
    returns the worst-case cost to show the developer; call again with go_ahead=true after their yes.
    bucket (gce): a bucket of the project for the reports. Returns at once with a run_id; preflight_report gives the
    reports when the replicas finish (usually 10 to 20 minutes; each replica deletes itself at the plan's max_minutes)."""
    def run():
        from . import preflight as pf
        ps = [pf.load_plan(Path(p)) for p in plans]
        total = sum(pf.worst_case(p)[0] for p in ps) if backend == "gce" else 0.0
        cap = max_usd or sum(float((p.get("limits") or {}).get("max_usd", 0.5)) for p in ps)
        changed = [p["job"] for p in ps if p["_job_changed"]]
        if backend == "gce" and not bucket:
            return _j({"error": "gce needs bucket: a bucket in the project for the reports"})
        if total > cap:
            return _j({"refused": f"worst case ${total:.2f} is over ${cap:.2f}: lower max_minutes or the machine size"})
        if not go_ahead:
            return _j({"started": False, "worst_case_usd": round(total, 2),
                       "each": {p["name"]: pf.worst_case(p)[1] for p in ps} if backend == "gce" else {},
                       "jobs_changed_since_drafted": changed,
                       "next": "tell the developer what runs where and the worst case; with their yes, call again "
                               "with go_ahead=true"})
        rec = pf.start(ps, backend, bucket)
        return _j({"started": True, "run_id": rec["run_id"], "replicas": rec["entries"],
                   "next": "preflight_report(run_id) in a few minutes"})
    return await anyio.to_thread.run_sync(run)


@mcp.tool()
async def preflight_report(run_id: str) -> str:
    """The reports of a preflight run: every failure with the log lines that explain it, warnings, what passed, and
    what was left out. A plan still running says so. Fix every failure in the job before the real run."""
    def run():
        from . import preflight as pf
        rec = pf.load_run(run_id)
        out = {}
        for name, rep in pf.collect(rec).items():
            out[name] = pf.summary(name, rep) if rep else "still running"
        return _j(out)
    return await anyio.to_thread.run_sync(run)


@mcp.prompt()
def prodproxy_playbook(task: str = "") -> str:
    """The loop for reproducing and fixing a production problem with prodproxy."""
    return PLAYBOOK + (f"\n\nTask: {task}" if task else "")


def _shutdown(*_: object) -> None:
    """Stop every replica this server started. Replicas run in their own process groups, so without this a session
    that ends without stop_replica (the agent forgot, or was stopped) leaves the service running and its port taken."""
    for s in list(_sessions.values()):
        rep, s.replica = s.replica, None
        if rep:
            try:
                rep.stop()
            except Exception:
                pass


def _project_setup() -> None:
    """PRODPROXY_PROJECT_DIR (the Claude Code plugin sets it to the open project) is where prodproxy works. Read-only
    passwords can live in that project's .prodproxy/.env (KEY=VALUE lines, gitignored); variables already set win."""
    d = os.getenv("PRODPROXY_PROJECT_DIR", "").strip()
    if d and Path(d).is_dir():
        os.chdir(d)
    env = Path(".prodproxy/.env")
    if env.is_file():
        for line in env.read_text().splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    _project_setup()
    import atexit
    import signal as _signal
    atexit.register(_shutdown)
    for sig in (_signal.SIGTERM, _signal.SIGHUP):
        _signal.signal(sig, lambda *_: (_shutdown(), os._exit(0)))
    try:
        mcp.run("stdio")
    finally:
        _shutdown()


if __name__ == "__main__":
    main()
