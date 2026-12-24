"""CONTEXT.md: everything prodproxy learned, written for a human and for a coding agent."""
from __future__ import annotations

import json
from pathlib import Path

from .sources import depevents
from .sources.jaeger import incident_summary
from .store import Store


def _j(x) -> str:
    return "```json\n" + json.dumps(x, indent=2, default=str) + "\n```"


def task_text(answers: dict) -> str:
    """The `task:` section of the answers file: a string, or {objective, ticket}."""
    t = answers.get("task")
    if isinstance(t, dict):
        return "\n".join(f"- {k}: {v}" for k, v in t.items())
    return str(t or "")


def _tpl(t: dict) -> str:
    nums = ", ".join(f"{k} p50 {v['p50']} max {v['max']}" for k, v in (t.get("numbers") or {}).items())
    return f"[{t['level']}] `{t['template']}`" + (f" ({nums})" if nums else "")


def privacy_lines(led: dict | None) -> list[str]:
    """CONTEXT.md section: what the privacy layer changed before anything from production was kept."""
    if not led:
        return []
    if led.get("mode") == "off":
        return ["## Privacy", "- **Off**: production values were kept as they are (privacy.mode: off in the answers file).", ""]
    rep = led.get("replaced") or {}
    out = ["## Privacy",
           f"- Mode {led.get('mode')}: personal and secret values from production were replaced before they were kept. "
           "Ids, emails, names, IPs and card numbers here are synthetic stand-ins, consistent across signals (the same "
           "stand-in means the same real value); secrets were removed.",
           "- Replaced: " + (", ".join(f"{k} {v}" for k, v in rep.items()) or "nothing found")]
    out += [f"- `{f}`: " + ", ".join(f"{k} x{v}" for k, v in c.items()) for f, c in list((led.get("fields") or {}).items())[:10]]
    return out + [""]


def app_logs_lines(app: dict) -> list[str]:
    """CONTEXT.md section for production application logs."""
    if not app:
        return []
    if app.get("refused"):
        return ["## Application logs in production", f"- Not read: {app['refused']}", ""]
    if app.get("stated"):
        return ["## Application logs in production (stated by the developer, not read)",
                *([f"- {n}" for n in app.get("notes") or []] or ["- (none stated)"]), ""]
    who = app.get("signed_in_as") or {}
    if app.get("source") == "file":
        out = ["## Application logs in production",
               f"- {app.get('total_lines')} lines from the log file `{app.get('path')}` for {app.get('service')}; levels {app.get('by_level')};"
               f" {app.get('restarts', 0)} process restarts in the events file. Messages are templates: ids, numbers, emails and quoted"
               " values are masked.", ""]
    else:
        out = ["## Application logs in production",
               f"- {app.get('total_lines')} lines from `{app.get('index')}` for {app.get('service')}, {app['window'][0]} to {app['window'][1]}"
               f" ({app.get('sampled_lines')} newest read); levels {app.get('by_level')}",
               f"- Read as `{who.get('user')}` (roles {who.get('roles')}); read-only verified: {app.get('how')}. Messages are templates: ids, "
               "numbers, emails and quoted values are masked.", ""]
    ew = app.get("errors_and_warnings") or {}
    if ew.get("templates"):
        out += [f"Errors and warnings ({ew.get('total')}):", *[f"- {_tpl(t)} x{t['count']}, e.g. trace {', '.join(t['trace_ids'][:2]) or 'n/a'}"
                                                              for t in ew["templates"]], ""]
    wins = app.get("around_incidents", [])
    empty = [w for w in wins if not any(w["lines"].values())]
    if empty:
        out += [f"- {len(empty)} incident window(s) have no log lines kept (older than the log store's retention, or the service "
                "logged nothing then).", ""]
    for w in [w for w in wins if any(w["lines"].values())][-6:]:
        out.append(f"Around {w['incident']} (lines before/during/after: {w['lines']['before']}/{w['lines']['during']}/{w['lines']['after']}):")
        if not w["lines"]["before"]:
            out += ["- No lines before it to compare with.", ""]
            continue
        out += [f"- {_tpl(t)}: {t['share_pct']['before']}% of lines before, {t['share_pct']['during']}% during, {t['share_pct']['after']}% after"
                + (" **still over-represented after the incident ended**" if t.get("still_elevated_after") else "")
                for t in w["spiking_templates"]] or ["- No log line changed its share of the logs: volume moved with traffic only."]
        out.append("")
    out += ["Most frequent templates overall:", *[f"- {_tpl(t)} x{t['count']}" for t in app.get("templates", [])[:8]], ""]
    return out


def write(store: Store, answers: dict, out: Path) -> Path:
    svc = answers["service"]
    logs, metrics, db, traces, replica = (store.latest(k) for k in ("logs", "metrics", "db", "traces", "replica"))
    approvals = store.rows("select ts, kind, action, decision, how from approvals order by id")
    runs = store.rows("select ts, attempt, outcome, detail from runs order by id")
    shape = logs.get("traffic_shape", {})
    load = replica.get("load_result", {})
    task = store.latest("task").get("text") or task_text(answers)
    replays = [(k.split(":", 1)[1], v) for k, v in replica.items() if k.startswith("replay:")]
    inc_lines = incident_summary(traces.get("dependency_incidents") or {})
    lines = [
        f"# CONTEXT: {svc['name']}",
        "",
        "Generated by prodproxy. Everything here came from read-only signals the user approved (see Approvals).",
        "Use it to build features, optimise, or reproduce and fix bugs against a local replica that behaves like production.",
        "",
        *(["## Task", task, ""] if task else []),
        *_gate_lines(store),
        *_projtests_lines(store),
        "## Run it locally",
        f"- Repo: `{svc['repo']}`",
        f"- Start: `{svc.get('start') or answers.get('replica', {}).get('start', '?')}` (the replica ran on port {replica.get('port', '?')})",
        f"- Health: `{answers.get('replica', {}).get('health') or svc.get('health', '/healthz')}`",
        *[f"- Dependency: {d}" for d in svc.get("dependencies", [])],
        "",
        f"## Production traffic shape (from {shape.get('source', 'logs')})",
        *([f"- Stated, not measured: no production signals were read. Treat these as the developer's best knowledge."]
          if shape.get("stated") else [f"- {shape.get('events', 0)} requests between {shape.get('first', '?')} and {shape.get('last', '?')}"]),
        *([f"- What users see: {shape['symptoms']}"] if shape.get("symptoms") else []),
        *[f"- Incident: {x}" for x in shape.get("incidents") or []],
        f"- Mean rate {shape.get('mean_rps')} req/s" + ("" if shape.get("stated") else f", peak {shape.get('peak_rpm')} req/min"),
        f"- Latency p50 {shape.get('latency_ms', {}).get('p50')} ms, p95 {shape.get('latency_ms', {}).get('p95')} ms",
        *([f"- Payload size: {shape.get('payload_size') or shape.get('payload_chars')}"]
          if shape.get('payload_size') or shape.get('payload_chars') else []),
        f"- Status codes {shape.get('status')}, error rate {shape.get('error_rate')}",
        f"- Degraded responses: {shape.get('degraded') or 'none'}",
        *([f"- Downstream calls per request (from production traces):", _j(shape["downstream_ms"])] if shape.get("downstream_ms") else []),
        "",
        *(["## Downstream incidents in production",
           *([f"- {x}" for x in inc_lines] or ["- None recorded: every dependency stayed healthy in the window."]),
           *(["- Replayed in front of the replica during load (see Harness log for when each phase started and ended)."]
             if answers.get("replica", {}).get("faults") else []), ""] if traces.get("dependency_incidents") is not None else []),
        *app_logs_lines(logs.get("app_logs") or {}),
        *depevents.lines(logs.get("dependency_events") or []),
        "## Metrics snapshot",
        _j(metrics.get("highlights", {})),
        "",
        "## Data shape (read-only, verified; stats only, no row values)",
        _j(db.get("profile", {"note": "no database configured"})),
        "",
        "## Tracing",
        f"- Found: {traces.get('tracing_found')}",
        f"- Recommendation: {traces.get('recommendation') or 'n/a'}",
        "",
        "## Where the time goes (replica traces)",
        *([f"- {t['traces']} traces captured. Browse them: `prodproxy traces` then http://127.0.0.1:4318",
           *([f"- Slowest: http://127.0.0.1:4318/#trace={t['slowest']['trace_id']} ({t['slowest']['dur_ms']} ms)"] if t.get("slowest") else []), "",
           "| span | count | avg ms | max ms |", "|---|---|---|---|",
           *[f"| {r['service']} · {r['span']} | {r['count']} | {r['avg_ms']} | {r['max_ms']} |" for r in t["spans_by_avg_ms"]]]
          if (t := traces.get("summary")) else ["- Replica ran without tracing."]),
        "",
        "## Replica vs production",
        "| | production | replica (laptop scale) |",
        "|---|---|---|",
        f"| p50 latency | {shape.get('latency_ms', {}).get('p50')} ms | {load.get('latency_ms', {}).get('p50')} ms |",
        f"| p95 latency | {shape.get('latency_ms', {}).get('p95')} ms | {load.get('latency_ms', {}).get('p95')} ms |",
        f"| error rate | {shape.get('error_rate')} | {load.get('error_rate')} |",
        f"| rate | {shape.get('mean_rps')} req/s | {load.get('target_rps')} req/s |",
        "",
        *(["## Replays", "| label | requests | ok | error rate | p50 ms | p95 ms | max ms |", "|---|---|---|---|---|---|---|",
           *[f"| {lb} | {r.get('requests')} | {r.get('ok')} | {r.get('error_rate')} | {r.get('latency_ms', {}).get('p50')} | "
             f"{r.get('latency_ms', {}).get('p95')} | {r.get('latency_ms', {}).get('max')} |" for lb, r in replays], "",
           *(["Replica logs per replay (templates; full lines via `replica_logs`):",
              *[f"- {lb}: levels {r['logs'].get('by_level')}; top: " + "; ".join(_tpl(t) + f" x{t['count']}" for t in r["logs"]["templates"][:3])
                for lb, r in replays if r.get("logs")], ""] if any(r.get("logs") for _, r in replays) else [])] if replays else []),
        "## Where to look first",
        *[f"- {x}" for x in replica.get("leads", [])],
        "",
        "## Harness log",
        *[f"- {ts} attempt {a}: {o} {d}" for ts, a, o, d in runs],
        "",
        *privacy_lines(store.latest("privacy").get("ledger")),
        "## Approvals",
        *[f"- {ts} {k}: {act} -> **{dec}** ({how})" for ts, k, act, dec, how in approvals],
        "",
    ]
    if logs.get("openobserve_template"):
        lines[lines.index("## Metrics snapshot"):lines.index("## Metrics snapshot")] = [
            "## Logs: learned OpenObserve link pattern", _j(logs["openobserve_template"]),
            "Example generated link (approve before opening):", f"`{logs.get('openobserve_example_link')}`", ""]
    out.write_text("\n".join(lines))
    return out


def _gate_lines(store: Store) -> list[str]:
    """CONTEXT.md sections: whether the bug was judged worth prodproxy's loop, and the user-facing flow it sits in."""
    g = store.latest("gate").get("decision") or {}
    if not g:
        return []
    out = ["## Fit decision", f"- {g.get('verdict')}" + (f" ({g.get('mode')} evidence)" if g.get("mode") else "")
           + (": " + "; ".join(g.get("reasons") or []) if g.get("reasons") else "")]
    out += [f"- {k.replace('_', ' ')}: {'unsure' if v is None else 'yes' if v else 'no'}" for k, v in (g.get("answers") or {}).items()]
    if store.latest("gate").get("escalated"):
        out.append("- Escalated: the normal fix was judged enough at first, then prodproxy was called in.")
    if g.get("why"):
        out.append(f"- Why: {g['why']}")
    out.append("")
    if g.get("flow"):
        out += ["## User-facing flow", g["flow"], ""]
    return out


def _projtests_lines(store: Store) -> list[str]:
    """CONTEXT.md section: the project's own tests before and after the fix."""
    t = store.latest("projtests")
    if not t:
        return []
    out = ["## Project tests"]
    for label in ("before", "after"):
        for r in t.get(label) or []:
            out.append(f"- {label}: `{r['run']}` ({r['kind']}): " + ("passed" if r["ok"] else
                       f"failed ({len(r['failing'])} failing" + (": " + ", ".join(r["failing"][:5]) if r["failing"] else "") + ")"))
    reg = t.get("regressions")
    if reg:
        out.append("- Regressions: " + (", ".join((reg.get("new_failures") or reg.get("suites_now_failing"))[:10])
                                        if reg.get("regressed") else "none"))
    out.append("")
    return out
