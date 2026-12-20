"""Logs: the most important signal.

Two ways in:
- programmatic: a log file path, or an OpenObserve base URL plus the *name* of an env var holding the token;
- manual: the user shares a few OpenObserve links. prodproxy learns the link pattern (org, stream, how the
  query and the time window are encoded) and later generates its own links for the user to approve and open.
"""
from __future__ import annotations

import base64
import json
import os
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

ROLE_KEYS = {
    "org": ("org_identifier", "org", "organization"),
    "stream": ("stream", "stream_name", "index", "streams"),
    "query": ("query", "sql", "q"),
    "from": ("from", "start_time", "start"),
    "to": ("to", "end_time", "end"),
    "period": ("period", "relative"),
}


def _is_b64(v: str) -> bool:
    try:
        return len(v) >= 8 and base64.b64decode(v + "=" * (-len(v) % 4), validate=True).decode().isprintable()
    except Exception:
        return False


def learn_openobserve(links: list[str]) -> dict:
    """Learn a link template from a few example links the user shared."""
    if not links:
        raise ValueError("need at least one example link")
    parts = urlsplit(links[0])
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    roles, fixed = {}, {}
    for k, v in params.items():
        role = next((r for r, keys in ROLE_KEYS.items() if k in keys), None)
        if role:
            roles[role] = k
        else:
            fixed[k] = v
    query_key = roles.get("query")
    encoding = "base64" if query_key and _is_b64(params[query_key]) else "plain"
    examples = []
    for link in links:
        p = dict(parse_qsl(urlsplit(link).query))
        q = p.get(query_key, "") if query_key else ""
        examples.append(base64.b64decode(q + "=" * (-len(q) % 4)).decode() if encoding == "base64" and q else q)
    # microsecond epochs are OpenObserve's default; detect from the magnitude of an example
    t = params.get(roles.get("from", ""), "")
    time_unit = "us" if t.isdigit() and len(t) >= 16 else "ms" if t.isdigit() and len(t) >= 13 else "s"
    return {"base": urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")), "roles": roles, "fixed": fixed,
            "org": params.get(roles.get("org", ""), ""), "stream": params.get(roles.get("stream", ""), ""),
            "query_encoding": encoding, "time_unit": time_unit, "example_queries": examples}


def openobserve_link(tpl: dict, query: str, start: datetime, end: datetime, stream: str | None = None) -> str:
    """Generate a link in the user's own pattern, for them to approve and open."""
    mult = {"us": 1_000_000, "ms": 1000, "s": 1}[tpl["time_unit"]]
    r, params = tpl["roles"], dict(tpl["fixed"])
    if "org" in r:
        params[r["org"]] = tpl["org"]
    if "stream" in r:
        params[r["stream"]] = stream or tpl["stream"]
    if "query" in r:
        params[r["query"]] = base64.b64encode(query.encode()).decode() if tpl["query_encoding"] == "base64" else query
    if "from" in r:
        params[r["from"]] = str(int(start.timestamp() * mult))
    if "to" in r:
        params[r["to"]] = str(int(end.timestamp() * mult))
    return tpl["base"] + "?" + urlencode(params)


def openobserve_search(base_url: str, org: str, sql: str, start: datetime, end: datetime, token_env: str) -> list[dict]:
    """Programmatic path: OpenObserve's search API. The token comes from an env var; prodproxy never stores it."""
    token = os.environ[token_env]
    r = httpx.post(f"{base_url.rstrip('/')}/api/{org}/_search",
                   headers={"Authorization": f"Basic {token}"},
                   json={"query": {"sql": sql, "start_time": int(start.timestamp() * 1e6), "end_time": int(end.timestamp() * 1e6), "size": 5000}},
                   timeout=60)
    r.raise_for_status()
    return r.json().get("hits", [])


def read_jsonl(path: Path, limit: int = 50_000) -> list[dict]:
    """The newest `limit` JSON lines of a request log."""
    from collections import deque
    out: deque = deque(maxlen=limit)
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return list(out)


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]


SIZE_KEYS = ("bytes", "request_bytes", "content_length", "body_bytes", "size", "jd_chars")
LATENCY_KEYS = ("total_ms", "latency_ms", "duration_ms", "elapsed_ms", "response_time_ms", "took_ms")


def stated_shape(cfg: dict) -> dict:
    """Production's shape as the developer states it, for projects with no observability or teams that won't share it.
    cfg (answers file, logs: mode: stated): rate_rps, latency_ms {p50, p95}, payload_bytes {p50, p90, p99, max},
    error_rate, symptoms (what users see), incidents (what happened, when). Marked as stated everywhere it is shown."""
    sizes = cfg.get("payload_bytes") or {}
    return {"source": "stated by the developer, not measured", "stated": True, "events": None,
            "mean_rps": cfg.get("rate_rps"), "latency_ms": cfg.get("latency_ms") or {},
            **({"payload_size": {"field": "stated", **{k: sizes.get(k) for k in ("p10", "p50", "p90", "p99", "max")}}} if sizes else {}),
            "error_rate": cfg.get("error_rate"), "status": {}, "degraded": {},
            "symptoms": cfg.get("symptoms"), "incidents": cfg.get("incidents") or []}


def traffic_shape(events: list[dict], ts_key="ts", path_key="path", latency_key=None, size_key=None, status_key="status") -> dict:
    """The shape of production traffic, from logs alone: rate, mix, latency, payload sizes, errors.
    size_key / latency_key: the fields holding each request's payload size and latency in ms; by default the first of
    SIZE_KEYS / LATENCY_KEYS the log has. A log with no size field gets no payload_size."""
    head = events[:5000]
    if size_key is None:
        size_key = next((k for k in SIZE_KEYS if any(e.get(k) is not None for e in head)), None)
    if latency_key is None:
        latency_key = next((k for k in LATENCY_KEYS if any(e.get(k) is not None for e in head)), "total_ms")
    ts = sorted(datetime.fromisoformat(e[ts_key]) for e in events if e.get(ts_key))
    if not ts:
        return {"events": 0}
    per_min = Counter(t.replace(second=0, microsecond=0) for t in ts)
    span_s = max((ts[-1] - ts[0]).total_seconds(), 1.0)
    lat = [float(e[latency_key]) for e in events if e.get(latency_key) is not None]
    sizes = [float(e[size_key]) for e in events if e.get(size_key) is not None] if size_key else []
    statuses = Counter(str(e.get(status_key, "?")) for e in events)
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
    return {
        "events": len(ts), "first": ts[0].isoformat(), "last": ts[-1].isoformat(),
        "mean_rps": round(len(ts) / span_s, 3), "peak_rpm": max(per_min.values()),
        "mean_gap_s": round(statistics.mean(gaps), 3) if gaps else None,
        "paths": dict(Counter(e.get(path_key, "?") for e in events).most_common(10)),
        "latency_ms": {"p50": _pct(lat, .5), "p95": _pct(lat, .95), "max": max(lat) if lat else None},
        **({"payload_size": {"field": size_key, "p10": _pct(sizes, .1), "p50": _pct(sizes, .5), "p90": _pct(sizes, .9),
                             "p99": _pct(sizes, .99), "max": max(sizes)}} if sizes else {}),
        "status": dict(statuses), "error_rate": round(sum(v for k, v in statuses.items() if k.startswith("5")) / len(events), 4),
        "degraded": dict(Counter(d for e in events for d in str(e.get("degraded") or "").split(",") if d and not d.startswith("why"))),
    }
