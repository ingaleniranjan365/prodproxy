"""Application logs from a plain text file, one line per entry, each starting with an ISO timestamp.

For services that log to stdout and have no log store: a supervisor (or the platform) stamps each line with the time
it was written. Process restarts come from an events file (JSON lines: {"ts", "event": "start" | "exit", ...}), and
each restart becomes an incident window, so lines that spike after a restart stand out the way lines that spike
after a dependency outage do.
"""
from __future__ import annotations

import json
import re
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import logtemplates as lt

# "2026-12-19T09:00:00.123Z rest of the line" (a UTC ISO time, then the original line)
_STAMPED = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\s+(.*)$")
# a logger's own clock at the start of the line ("09:00:00.123 " or "2026-12-19 09:00:00,123 "), already in the stamp
_OWN_TIME = re.compile(r"^(?:\d{4}-\d{2}-\d{2}[ T])?\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+")
# the first severity word in the line, e.g. "[main] ERROR com.x.Y - ..."
_LEVEL = re.compile(r"\b(TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR|FATAL|SEVERE)\b")
# a printed exception's first line, e.g. "java.io.FileNotFoundException: /data/index-3 (No such file or directory)"
_EXCEPTION = re.compile(r"^(?:Exception in thread \"[^\"]*\" )?[\w.$]+(?:Exception|Error)\b")


def _ts(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def read(path: Path, max_lines: int = 20000) -> list[dict]:
    """The newest max_lines entries as [{ts (epoch s), level, body}]. Stack frames ("at ...") are dropped."""
    out = []
    with Path(path).open(errors="ignore") as f:
        for raw in deque(f, maxlen=max_lines * 3):
            m = _STAMPED.match(raw.rstrip("\n"))
            if not m:
                continue
            rest = _OWN_TIME.sub("", m.group(2))
            if not rest.strip() or rest.lstrip().startswith(("at ", "... ")) or rest.startswith(("\t", "    ")):
                continue
            lv = _LEVEL.search(rest[:120])
            level = lv.group(1) if lv else ("ERROR" if _EXCEPTION.match(rest.strip()) else "INFO")
            out.append({"ts": _ts(m.group(1)).timestamp(), "level": "ERROR" if level == "SEVERE" else level, "body": rest.strip()})
    return out[-max_lines:]


def restarts(events: Path) -> list[dict]:
    """Process restarts from the events file: [{dependency, mode: "down", start, end, how}] (ISO times)."""
    out, down = [], None
    if not Path(events).exists():
        return out
    for line in Path(events).read_text(errors="ignore").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("event") == "exit":
            down = e
        elif e.get("event") == "start" and down:
            out.append({"dependency": "process", "mode": "down", "start": down["ts"], "end": e["ts"],
                        "how": down.get("how", "")})
            down = None
    return out


def summary(cfg: dict, incidents: list[dict] | None = None) -> dict:
    """What the service logged: the whole file, errors and warnings on their own, and around each restart."""
    recs = read(Path(cfg["path"]), int(cfg.get("max_lines", 20000)))
    out = {"source": "file", "path": cfg["path"], "service": cfg.get("service"), "total_lines": len(recs),
           **{k: v for k, v in lt.summarise(recs, top=int(cfg.get("top", 15))).items() if k != "lines"}}
    bad = [r for r in recs if lt.level(r["level"]) in ("WARN", "ERROR", "FATAL")]
    out["errors_and_warnings"] = {"total": len(bad), **{k: v for k, v in lt.summarise(bad, top=10).items() if k != "lines"}}
    around = []
    post = timedelta(minutes=float(cfg.get("after_incident_minutes", 5)))
    for inc in (incidents or [])[-int(cfg.get("max_incident_windows", 6)):]:
        s, e = _ts(inc["start"]), _ts(inc["end"])
        pre = timedelta(minutes=5)
        before = [r for r in recs if s.timestamp() - pre.total_seconds() <= r["ts"] < s.timestamp()]
        during = [r for r in recs if s.timestamp() <= r["ts"] <= e.timestamp() + 1]
        after = [r for r in recs if e.timestamp() + 1 < r["ts"] <= (e + post).timestamp()]
        around.append({"incident": f"process restart ({inc.get('how') or 'exit'}) {inc['start'][:19]} to {inc['end'][:19]}",
                       "lines": {"before": len(before), "during": len(during), "after": len(after)},
                       "spiking_templates": lt.spikes(before, during, after, pre.total_seconds(),
                                                      max((e - s).total_seconds(), 1), post.total_seconds())})
    out["around_incidents"] = around
    out["restarts"] = len(incidents or [])
    return out


def search(cfg: dict, text: str = "", level: str = "", start: str = "", end: str = "", limit: int = 15) -> dict:
    """Follow-up search of the file: matching templates and the newest matching lines."""
    recs = read(Path(cfg["path"]), int(cfg.get("max_lines", 20000)))
    lo = _ts(start).timestamp() if start else float("-inf")
    hi = _ts(end).timestamp() if end else float("inf")
    hits = [r for r in recs if lo <= r["ts"] <= hi and (not text or text.lower() in r["body"].lower())
            and (not level or lt.level(r["level"]) == lt.level(level))]
    summ = lt.summarise(hits, top=limit)
    newest = [{"ts": datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="milliseconds"), "level": r["level"],
               "template": lt.template(r["body"])[0]} for r in hits[-limit:]]
    return {"matches": len(hits), "templates": summ["templates"], "newest": newest}
