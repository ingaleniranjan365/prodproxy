"""Turn log lines into templates an agent can reason about, without copying production data into its context.

"Payment gateway busy after 8003 ms: order 9f1c…-…-… accepted with payment pending" becomes
"Payment gateway busy after <n> ms: order <id> accepted with payment pending", with the numbers summarised per slot
(n=… p50 8001 max 8003). IDs, emails, IPs and quoted strings are masked; trace ids are kept so the agent can jump
from a template to the traces that wrote it.
"""
from __future__ import annotations

import re
from collections import defaultdict

# Each pattern masks one kind of value in a log message. Order matters: longer, more specific shapes first.
_MASKS = [
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<id>"),  # UUIDs
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),                                                  # email addresses
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"),                                          # IPv4, optional port
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{12,}\b"), "<id>"),                # long hex ids (mixed digits and letters)
    (re.compile(r"\b[A-Za-z_]+\d{4,}\b"), "<id>"),                                                           # word-plus-number ids (frame001488, order12345)
    (re.compile(r"\"[^\"]{0,200}\"|'[^']{0,200}'"), "<str>"),                                               # quoted strings
]
_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")  # a standalone number, not part of a word or a dotted name

ERROR_LEVELS = ("ERROR", "FATAL", "CRITICAL", "EMERGENCY", "ALERT")
WARN_LEVELS = ("WARN", "WARNING")


def level(severity) -> str:
    """Normalise a severity text (or OTLP severity number) to TRACE/DEBUG/INFO/WARN/ERROR/FATAL."""
    if isinstance(severity, (int, float)) and severity:
        n = int(severity)
        return "TRACE" if n <= 4 else "DEBUG" if n <= 8 else "INFO" if n <= 12 else "WARN" if n <= 16 else "ERROR" if n <= 20 else "FATAL"
    s = str(severity or "").upper().strip()
    if s.startswith("WARN"):
        return "WARN"
    if s in ERROR_LEVELS[1:]:
        return "FATAL" if s == "FATAL" else "ERROR"
    return s or "UNSET"


def template(message: str) -> tuple[str, list[float]]:
    """(template, numbers) for one log message."""
    msg = " ".join(str(message or "").split())[:500]
    for rx, token in _MASKS:
        msg = rx.sub(token, msg)
    nums: list[float] = []

    def take(m):
        nums.append(float(m.group(0)))
        return "<n>"
    return _NUM.sub(take, msg), nums


def _pct(xs: list[float], p: float):
    if not xs:
        return None
    xs = sorted(xs)
    v = xs[min(len(xs) - 1, int(p * len(xs)))]
    return int(v) if v == int(v) else round(v, 2)


def summarise(records: list[dict], top: int = 20, trace_samples: int = 3) -> dict:
    """records: [{ts (epoch s), level, body, trace_id}] -> counts by level and the most frequent templates.

    Templates are ranked errors first, then warnings, then by count, because one new error line usually matters
    more than a thousand routine info lines."""
    by_level: dict[str, int] = defaultdict(int)
    groups: dict[tuple, dict] = {}
    for r in records:
        lv = level(r.get("level"))
        by_level[lv] += 1
        tpl, nums = template(r.get("body", ""))
        g = groups.setdefault((lv, tpl), {"level": lv, "template": tpl, "count": 0, "first": r.get("ts"), "last": r.get("ts"),
                                           "slots": defaultdict(list), "trace_ids": []})
        g["count"] += 1
        ts = r.get("ts")
        if ts is not None:
            g["first"] = min(g["first"], ts) if g["first"] is not None else ts
            g["last"] = max(g["last"], ts) if g["last"] is not None else ts
        for i, x in enumerate(nums[:4]):
            g["slots"][i].append(x)
        if r.get("trace_id") and len(g["trace_ids"]) < trace_samples and r["trace_id"] not in g["trace_ids"]:
            g["trace_ids"].append(r["trace_id"])
    rank = {"FATAL": 0, "ERROR": 1, "WARN": 2}
    out = []
    for g in sorted(groups.values(), key=lambda g: (rank.get(g["level"], 3), -g["count"]))[:top]:
        g["numbers"] = {f"n{i + 1}": {"p50": _pct(v, .5), "max": _pct(v, 1.0)} for i, v in g.pop("slots").items()} or None
        out.append(g)
    return {"lines": len(records), "by_level": dict(sorted(by_level.items())), "templates": out}


def spikes(baseline: list[dict], during: list[dict], after: list[dict], baseline_s: float, during_s: float, after_s: float,
           top: int = 12) -> list[dict]:
    """Templates whose share of the service's log lines grew during an incident, or stayed grown after it ended.

    Shares, not rates: when traffic rises, every routine line rises with it, and that says nothing. A line that goes
    from 2% of the logs to 30% does. The 'after' window is the interesting one for bugs that outlive their trigger: a
    line still over-represented after the dependency recovered points at the service's own behaviour, not the outage.
    New errors and warnings count even when rare."""
    def group(recs):
        c: dict[tuple, list] = defaultdict(list)
        for r in recs:
            c[(level(r.get("level")), template(r.get("body", ""))[0])].append(r)
        return c
    if not baseline:  # nothing to compare with: no claim about what changed
        return []
    b, d, a = group(baseline), group(during), group(after)
    nb, nd, na = len(baseline), max(len(during), 1), max(len(after), 1)

    def grew(key, g, n):
        cnt = len(g.get(key, []))
        share, base = cnt / n, len(b.get(key, [])) / nb
        rare_new_problem = key[0] in ("ERROR", "FATAL", "WARN") and base == 0 and cnt >= 1
        new_line = base == 0 and cnt >= 3   # a line the service never wrote before, now written again and again
        return rare_new_problem or new_line or (cnt >= 3 and share >= 2 * base + 0.02)
    out = []
    for key in set(d) | set(a):
        up_during, up_after = grew(key, d, nd), grew(key, a, na)
        if not (up_during or up_after):
            continue
        sample = d.get(key) or a.get(key)
        tids = [r["trace_id"] for r in sample if r.get("trace_id")][:3]
        nums = [template(r.get("body", ""))[1] for r in sample]
        slot = {f"n{i + 1}": {"p50": _pct([n[i] for n in nums if len(n) > i], .5), "max": _pct([n[i] for n in nums if len(n) > i], 1.0)}
                for i in range(min(4, max((len(n) for n in nums), default=0)))} or None
        cb, cd, ca = len(b.get(key, [])), len(d.get(key, [])), len(a.get(key, []))
        out.append({"level": key[0], "template": key[1],
                    "share_pct": {"before": round(100 * cb / nb, 1), "during": round(100 * cd / nd, 1), "after": round(100 * ca / na, 1)},
                    "per_min": {"before": round(cb / max(baseline_s, 1) * 60, 2), "during": round(cd / max(during_s, 1) * 60, 2),
                                "after": round(ca / max(after_s, 1) * 60, 2)},
                    "count": {"during": cd, "after": ca}, "numbers": slot, "trace_ids": tids, "still_elevated_after": up_after})
    rank = {"FATAL": 0, "ERROR": 1, "WARN": 2}
    return sorted(out, key=lambda x: (not x["still_elevated_after"], rank.get(x["level"], 3),
                                      -max(x["share_pct"]["during"], x["share_pct"]["after"])))[:top]
