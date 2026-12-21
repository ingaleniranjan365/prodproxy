"""A dependency's own event log, as its provider keeps it: a managed database's or cache's maintenance, failovers,
endpoint changes and restarts (ElastiCache or RDS events, a cloud status feed exported to a file).

One JSON object per line with an ISO `ts` and a `message` (or `event`); other fields are kept as they are.
"""
from __future__ import annotations

import json
from pathlib import Path


def read(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(errors="ignore").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("ts") and (d.get("message") or d.get("event")):
            out.append(d)
    return sorted(out, key=lambda d: d["ts"])


def summary(spec: dict, keep: int = 40) -> dict:
    ev = read(Path(spec["path"]))
    return {"dependency": spec.get("dependency", "?"), "path": spec["path"], "total": len(ev),
            "first": ev[0]["ts"] if ev else None, "last": ev[-1]["ts"] if ev else None,
            "events": [{"ts": e["ts"], "message": e.get("message") or e.get("event"),
                        **{k: v for k, v in e.items() if k not in ("ts", "message", "event", "source")}} for e in ev[-keep:]]}


def lines(found: list[dict]) -> list[str]:
    """CONTEXT.md section."""
    if not found:
        return []
    out = ["## Dependency events in production (the provider's own event log)"]
    for f in found:
        if f.get("refused"):
            out += [f"- {f.get('dependency')}: not read: {f['refused']}"]
            continue
        out += [f"- {f['dependency']}: {f['total']} events from {f['first']} to {f['last']} (`{f['path']}`)"]
        out += [f"  - {e['ts']} {e['message']}" for e in f["events"]]
    return out + [""]
