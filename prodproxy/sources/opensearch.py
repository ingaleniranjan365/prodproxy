"""Application logs from OpenSearch, through a read-only, index-scoped login.

prodproxy never asks for a production admin login. It signs in as a user whose role can only read the log indexes
(see examples/otel-demo/opensearch-readonly.sh), proves that before reading anything, and hands the agent templates
and counts, not raw log dumps:

- prove_read_only: a delete-by-query for a document id that cannot exist. A read-only role is refused (403), so
  prodproxy goes on. A role that can write would delete nothing, and prodproxy refuses to use it.
- summary: counts by level and the most frequent templates (errors first) over a window.
- around_incidents: for each dependency incident found in production traces, which log templates spiked during it,
  and which stayed elevated after the dependency recovered.

Secrets stay in environment variables: the answers file names them (user_env, password_env or api_key_env).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx

from .. import logtemplates as lt

# Field names the OpenTelemetry Collector's opensearch exporter writes (the "ss4o" schema); override in the answers file.
DEFAULT_FIELDS = {"time": "@timestamp", "service": "resource.service.name", "level": "severity.text", "body": "body",
                  "trace_id": "traceId", "span_id": "spanId"}


class NotReadOnly(RuntimeError):
    pass


class Unsecured(RuntimeError):
    pass


def client(cfg: dict) -> httpx.Client:
    headers, auth = {}, None
    if cfg.get("api_key_env"):
        headers["Authorization"] = f"ApiKey {os.environ[cfg['api_key_env']]}"
    elif cfg.get("user_env") or cfg.get("user"):
        user = os.environ[cfg["user_env"]] if cfg.get("user_env") else cfg["user"]
        auth = (user, os.environ[cfg["password_env"]])
    verify = cfg.get("ca_file") or not cfg.get("insecure_tls", False)
    extra = {"transport": cfg["_transport"]} if cfg.get("_transport") else {}  # tests pass a fake OpenSearch here
    return httpx.Client(base_url=cfg["base_url"].rstrip("/"), headers=headers, auth=auth, verify=verify, timeout=cfg.get("timeout_s", 30), **extra)


def whoami(c: httpx.Client) -> dict:
    """Who prodproxy is signed in as. Without the security plugin there is no 'who', and anyone can write."""
    r = c.get("/_plugins/_security/authinfo")
    if r.status_code in (400, 404):
        raise Unsecured("this OpenSearch has no security plugin: anyone who can reach it can read and change the logs. "
                        "Turn security on and give prodproxy a read-only role (see examples/otel-demo/opensearch-readonly.sh).")
    r.raise_for_status()
    j = r.json()
    return {"user": j.get("user_name"), "roles": j.get("roles", []), "backend_roles": j.get("backend_roles", [])}


def prove_read_only(c: httpx.Client, index: str) -> dict:
    """A write must fail. Delete-by-query for one random document id: there is nothing to delete, so even a role that
    can write changes nothing, but a read-only role is refused the action outright."""
    probe = f"prodproxy-read-only-probe-{uuid.uuid4()}"
    r = c.post(f"/{index}/_delete_by_query", params={"conflicts": "proceed", "refresh": "false"},
               json={"query": {"ids": {"values": [probe]}}})
    if r.status_code == 403:
        return {"read_only_verified": True, "how": "delete-by-query refused (403)"}
    if r.status_code == 404:
        raise NotReadOnly(f"index {index!r} not found, so the read-only check is inconclusive; check the index pattern")
    raise NotReadOnly(f"this login can write to {index!r} (delete-by-query returned {r.status_code}); refusing to use it. "
                      "Give prodproxy a role with only read permissions on the log indexes. (If no index matches the pattern "
                      "yet, the check can't tell: wait until the service has logged something.)")


def _get(doc: dict, dotted: str):
    """Field from an OpenSearch document, whether nested ({'severity': {'text': ..}}) or flat ({'severity.text': ..})."""
    if dotted in doc:
        return doc[dotted]
    cur = doc
    parts = dotted.split(".")
    for i, p in enumerate(parts):
        if not isinstance(cur, dict):
            return None
        rest = ".".join(parts[i:])
        if rest in cur:
            return cur[rest]
        cur = cur.get(p)
    return cur


def _ts(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
    s = str(v).replace("Z", "+00:00")
    if "." in s:  # OpenSearch may keep nanoseconds; Python takes microseconds
        head, frac = s.split(".", 1)
        digits = "".join(ch for ch in frac if ch.isdigit())
        s = f"{head}.{digits[:6]}{frac[len(digits):]}"
    return datetime.fromisoformat(s).timestamp()


def search(c: httpx.Client, cfg: dict, start: datetime, end: datetime, text: str = "", levels: tuple[str, ...] = (),
           size: int = 5000) -> tuple[list[dict], int]:
    """Log records for the service between start and end, newest first: ([{ts, level, body, trace_id}], total)."""
    f = {**DEFAULT_FIELDS, **(cfg.get("fields") or {})}
    must: list[dict] = [{"range": {f["time"]: {"gte": start.isoformat(), "lt": end.isoformat()}}},
                        {"match_phrase": {f["service"]: cfg["service"]}}]
    if text:
        must.append({"match_phrase": {f["body"]: text}})
    if levels:
        must.append({"bool": {"should": [{"match": {f["level"]: lv}} for lv in levels], "minimum_should_match": 1}})
    r = c.post(f"/{cfg.get('index', 'otel-logs-*')}/_search", json={
        "size": min(size, 10000), "track_total_hits": True, "sort": [{f["time"]: "desc"}],
        "_source": [f["time"], f["level"], f["body"], f["trace_id"], f["span_id"], "severity.number", "severityNumber"],
        "query": {"bool": {"filter": must}}})
    r.raise_for_status()
    j = r.json()
    recs = []
    for h in j["hits"]["hits"]:
        d = h["_source"]
        lvl = _get(d, f["level"]) or _get(d, "severity.number") or _get(d, "severityNumber")
        body = _get(d, f["body"])
        if isinstance(body, dict):  # structured bodies: keep the message-like part
            body = body.get("message") or body.get("msg") or str(body)
        recs.append({"ts": _ts(_get(d, f["time"])), "level": lvl, "body": body or "", "trace_id": _get(d, f["trace_id"]) or None})
    total = j["hits"]["total"]["value"] if isinstance(j["hits"]["total"], dict) else j["hits"]["total"]
    return recs, total


def _parse(t: str) -> datetime:
    return datetime.fromisoformat(t.replace("Z", "+00:00"))


def merge_windows(incidents: list[dict], gap: timedelta) -> list[dict]:
    """Incidents closer together than `gap` become one window, so the lines after one blip aren't counted as the
    'after' of the next, and a run of short slowdowns reads as the one episode it was."""
    merged: list[dict] = []
    for inc in sorted(incidents, key=lambda i: i["start"]):
        s, e = _parse(inc["start"]), _parse(inc["end"])
        if merged and s - _parse(merged[-1]["end"]) < gap:
            m = merged[-1]
            m["end"] = max(_parse(m["end"]), e).isoformat()
            m["parts"].append(f"{inc.get('mode', '')} {inc['start'][11:19]}".strip())
            if inc.get("mode") == "down":
                m["mode"] = "down"
            if inc.get("dependency") not in m["dependency"].split(", "):
                m["dependency"] += f", {inc.get('dependency')}"
        else:
            merged.append({**inc, "start": s.isoformat(), "end": e.isoformat(), "dependency": inc.get("dependency") or "",
                           "parts": [f"{inc.get('mode', '')} {inc['start'][11:19]}".strip()]})
    return merged


def summary(cfg: dict, incidents: list[dict] | None = None, now: datetime | None = None) -> dict:
    """What the service logged in production: the whole lookback window, and around each recorded incident.
    incidents: [{dependency, mode, start, end}] from the Jaeger dependency profile (ISO times)."""
    now = now or datetime.now(timezone.utc)
    lookback = timedelta(hours=float(cfg.get("lookback_hours", 6)))
    with client(cfg) as c:
        who = whoami(c)
        ro = prove_read_only(c, cfg.get("index", "otel-logs-*"))
        recs, total = search(c, cfg, now - lookback, now, size=int(cfg.get("max_lines", 5000)))
        out = {"source": "opensearch", "index": cfg.get("index", "otel-logs-*"), "service": cfg["service"],
               "signed_in_as": who, **ro, "window": [(now - lookback).isoformat(timespec="seconds"), now.isoformat(timespec="seconds")],
               "total_lines": total, "sampled_lines": len(recs), **lt.summarise(recs, top=int(cfg.get("top", 15)))}
        out.pop("lines", None)
        # errors and warnings are rarer and matter more: fetch them on their own so a busy info log can't crowd them out
        bad, bad_total = search(c, cfg, now - lookback, now, levels=lt.WARN_LEVELS + lt.ERROR_LEVELS, size=2000)
        out["errors_and_warnings"] = {"total": bad_total, **{k: v for k, v in lt.summarise(bad, top=10).items() if k != "lines"}}
        around = []
        # outages ("down") are what a log window should centre on; brief slowdowns are background noise on a busy
        # laptop, so they get windows only when there was no outage at all
        downs = [i for i in incidents or [] if i.get("mode") == "down"]
        chosen = downs or (incidents or [])
        gap = timedelta(minutes=float(cfg.get("merge_incidents_within_minutes", 2)))
        for inc in merge_windows(chosen, gap)[-int(cfg.get("max_incident_windows", 6)):]:
            s, e = _parse(inc["start"]), _parse(inc["end"])
            pre = max(timedelta(minutes=10), e - s)
            post = timedelta(minutes=float(cfg.get("after_incident_minutes", 10)))
            before, _ = search(c, cfg, s - pre, s)
            during, _ = search(c, cfg, s, e + timedelta(seconds=1))
            after, _ = search(c, cfg, e + timedelta(seconds=1), min(e + post, now))
            label = f"{inc.get('dependency')} {inc.get('mode', '')} {inc['start'][:19]} to {inc['end'][:19]}"
            if len(inc.get("parts", [])) > 1:
                label += f" ({len(inc['parts'])} incidents merged: {', '.join(inc['parts'])})"
            around.append({"incident": label,
                           "lines": {"before": len(before), "during": len(during), "after": len(after)},
                           "spiking_templates": lt.spikes(before, during, after, pre.total_seconds(), max((e - s).total_seconds(), 1),
                                                          max(min(post, now - e).total_seconds(), 1))})
        out["around_incidents"] = around
    return out


def drill(cfg: dict, text: str = "", level: str = "", start: str = "", end: str = "", limit: int = 15) -> dict:
    """Templates matching some text (and level, window), with sample trace ids: the agent's follow-up question."""
    now = datetime.now(timezone.utc)
    s = _parse(start) if start else now - timedelta(hours=float(cfg.get("lookback_hours", 6)))
    e = _parse(end) if end else now
    levels = {"ERROR": lt.ERROR_LEVELS, "WARN": lt.WARN_LEVELS}.get(level.upper(), (level,) if level else ())
    with client(cfg) as c:
        prove_read_only(c, cfg.get("index", "otel-logs-*"))
        recs, total = search(c, cfg, s, e, text=text, levels=levels, size=5000)
    res = lt.summarise(recs, top=limit)
    return {"query": {"text": text, "level": level, "start": s.isoformat(timespec="seconds"), "end": e.isoformat(timespec="seconds")},
            "total_lines": total, "sampled_lines": res.pop("lines"), **res}
