"""The developer's review of production signals before the agent sees them (privacy.review: true in the answers file).

prodproxy collects into a pending store, already through the privacy layer, and shows the developer what the agent would
get: each source, what it holds, which fields were replaced with synthetic stand-ins and how often, and examples (of
stand-ins, never of real values). The developer approves or drops each source. Only approved sources reach the store the
agent reads; every decision is recorded under Approvals.

The developer answers in one of two places, both outside the agent:
- the MCP client's own form (MCP elicitation; Claude Code shows it as a dialog), during the collect call;
- or, where the client has no forms, `prodproxy review` in a terminal. The decision is signed with the project's privacy
  key, which the agent can't read when the sandbox settings from `prodproxy secure` are in place, so a decision file the
  agent writes itself is rejected. The command refuses to run without a terminal.

Sources marked `synthetic: true` hold no production data and are approved without asking.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import shutil
import sys
from pathlib import Path

from .store import Store

# Which findings belong to which source the developer decides on. Anything not listed (the task, the repo scan, the
# privacy ledger) is not production data and always passes.
GROUPS = {
    "request_logs": ("Production requests: traffic shape, latency, status codes", [("logs", "traffic_shape")], ("logs", "production_traces")),
    "traces": ("Production traces: per-dependency latency and incidents", [("traces", "production_downstream_ms"), ("traces", "dependency_incidents")], ("production_traces",)),
    "app_logs": ("Production application logs: message templates, levels, lines around incidents", [("logs", "app_logs"), ("logs", "process_restarts")], ("app_logs", "logs")),
    "dependency_events": ("A managed dependency's event log (maintenance, failovers)", [("logs", "dependency_events")], ("dependency_events",)),
    "metrics": ("Production metrics", [("metrics", "highlights"), ("metrics", "requested_queries")], ("metrics",)),
    "db": ("Database profile (shape and statistics)", [("db", "profile")], ("db",)),
}


def _group_of(kind: str, key: str) -> str | None:
    for g, (_, items, _) in GROUPS.items():
        if (kind, key) in items:
            return g
    return None


def _sources(answers: dict, group: str) -> list[dict]:
    """The answers file's sections that feed a group and actually read something (not stated or manual)."""
    cfgs = []
    for s in GROUPS[group][2]:
        v = answers.get(s)
        cfgs += v if isinstance(v, list) else [v] if isinstance(v, dict) else []
    return [c for c in cfgs if c and c.get("mode", "file") not in ("stated", "manual")]


def _synthetic(answers: dict, group: str) -> bool:
    cfgs = _sources(answers, group)
    return bool(cfgs) and all(c.get("synthetic") for c in cfgs)


def disclosure(pending: Store, answers: dict) -> dict:
    """What the agent would see, per source: size, fields replaced, synthetic examples."""
    ledger = pending.latest("privacy").get("ledger") or {}
    groups: dict[str, dict] = {}
    for kind, key, value in pending.rows("select kind, key, value from findings order by id"):
        g = _group_of(kind, key)
        if not g:
            continue
        d = groups.setdefault(g, {"title": GROUPS[g][0], "items": [], "bytes": 0, "synthetic_source": _synthetic(answers, g)})
        if key not in d["items"]:
            d["items"].append(f"{kind}.{key}")
        d["bytes"] += len(value)
    prefixes = {g: [i for i in d["items"]] for g, d in groups.items()}
    for g, d in groups.items():
        d["replaced"] = {f: c for f, c in (ledger.get("fields") or {}).items() if any(f.startswith(p) for p in prefixes[g])}
    return {"mode": ledger.get("mode", "off"), "replaced": ledger.get("replaced", {}),
            "synthetic_examples": ledger.get("synthetic_examples", {}), "groups": groups}


def render(d: dict) -> str:
    out = ["# What the agent will see from production", "",
           f"Privacy mode: {d['mode']}. Replaced with synthetic stand-ins: "
           + (", ".join(f"{k} {v}" for k, v in d["replaced"].items()) or "nothing") + ".", ""]
    for g, x in d["groups"].items():
        out.append(f"## {x['title']}" + (" (synthetic source: approved without asking)" if x["synthetic_source"] else ""))
        out.append(f"- holds {', '.join(x['items'])} ({x['bytes']:,} bytes)")
        for f, c in list(x["replaced"].items())[:8]:
            out.append(f"- `{f}`: " + ", ".join(f"{k} x{v}" for k, v in c.items()))
        out.append("")
    if d["synthetic_examples"]:
        out += ["Examples of stand-ins (not real values): " + "; ".join(f"{k}: {', '.join(v)}" for k, v in d["synthetic_examples"].items()), ""]
    return "\n".join(out)


def commit(pending: Store, store: Store, decisions: dict[str, bool], how: str) -> list[str]:
    """Copy approved sources' findings from pending into the store; record each decision. Returns the approved groups."""
    approved = []
    for g, ok in decisions.items():
        store.approval("privacy-review", f"use {GROUPS[g][0].split(':')[0].lower()} for the agent", g,
                       "approved" if ok else "denied", how)
        if ok:
            approved.append(g)
    for kind, key, value in pending.rows("select kind, key, value from findings order by id"):
        g = _group_of(kind, key)
        if g is None or decisions.get(g):
            store.db.execute("insert into findings (ts, kind, key, value) values (datetime('now'),?,?,?)", (kind, key, value))
    for row in pending.rows("select kind, mode, config, status, updated from sources"):
        store.db.execute("insert or replace into sources values (?,?,?,?,?)", row)
    for row in pending.rows("select ts, kind, action, target, decision, how from approvals"):
        store.db.execute("insert into approvals (ts, kind, action, target, decision, how) values (?,?,?,?,?,?)", row)
    store.db.commit()
    return approved


# --- the terminal path, with a signed decision ---------------------------------------------------------------------
def digest(pending_path: Path) -> str:
    return hashlib.sha256(Path(pending_path).read_bytes()).hexdigest()


def sign(key: bytes, payload: dict) -> str:
    return hmac.new(key, json.dumps(payload, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def write_decision(out: Path, key: bytes, pending_path: Path, decisions: dict[str, bool]) -> Path:
    payload = {"pending": digest(pending_path), "decisions": decisions}
    p = out / "review-decision.json"
    p.write_text(json.dumps({**payload, "signature": sign(key, payload)}, indent=1))
    return p


def read_decision(out: Path, key: bytes, pending_path: Path) -> dict[str, bool] | None:
    """The developer's signed decision for exactly this pending collection, or None (none yet, stale or forged)."""
    p = out / "review-decision.json"
    if not p.exists() or not Path(pending_path).exists():
        return None
    try:
        d = json.loads(p.read_text())
        payload = {"pending": d["pending"], "decisions": d["decisions"]}
        if d["pending"] != digest(pending_path) or not hmac.compare_digest(d["signature"], sign(key, payload)):
            return None
        return {k: bool(v) for k, v in d["decisions"].items()}
    except (ValueError, KeyError):
        return None


def ask_terminal(d: dict) -> dict[str, bool]:
    """Ask the developer, source by source. Refuses without a terminal: an agent's shell has none."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("prodproxy review needs a terminal: run it yourself, not through an agent")
    print(render(d))
    out = {}
    for g, x in d["groups"].items():
        if x["synthetic_source"]:
            out[g] = True
            continue
        out[g] = input(f"Let the agent use: {x['title']}? [y/N] ").strip().lower() in ("y", "yes")
    return out


def needs_review(priv, answers: dict) -> bool:
    if priv is None or not priv.review:
        return False
    return any(_sources(answers, g) and not _synthetic(answers, g) for g in GROUPS)


def fresh_pending(out: Path) -> Store:
    p = Path(out) / "pending" / "context.db"
    if p.parent.exists():
        shutil.rmtree(p.parent)
    return Store(p)
