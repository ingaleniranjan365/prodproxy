"""Production traffic shape from traces, when traces are the best signal there is (no request logs).

Reads Jaeger's query API (the same one the Jaeger UI uses) for one service operation and returns the shape prodproxy
needs: rate, latency percentiles, error rate, and which downstream calls that operation makes and how long each takes.
The downstream breakdown is what lets prodproxy narrow a slow request down to one dependency."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import httpx


def _tags(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))], 1)


def _lookback_s(lookback: str) -> int:
    n, unit = int(lookback[:-1]), lookback[-1]
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


def _json_objects(text: str) -> list[dict]:
    """The v3 API streams results: one JSON object, or several back to back."""
    dec, i, out = json.JSONDecoder(), 0, []
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        obj, i = dec.raw_decode(text, i)
        out.append(obj)
    return out


def otlp_to_legacy(results: list[dict]) -> list[dict]:
    """OTLP JSON (Jaeger api/v3) -> the legacy trace shape traffic_shape reads."""
    kinds = {1: "internal", 2: "server", 3: "client", 4: "producer", 5: "consumer"}
    traces: dict[str, dict] = {}
    for res in results:
        for rs in (res.get("result") or res).get("resourceSpans", []):
            svc = next((a["value"].get("stringValue") for a in rs.get("resource", {}).get("attributes", []) if a["key"] == "service.name"), "?")
            for ss in rs.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    t = traces.setdefault(sp["traceId"], {"spans": [], "processes": {}})
                    t["processes"][svc] = {"serviceName": svc}
                    k = sp.get("kind", 0)
                    k = kinds.get(k, str(k).replace("SPAN_KIND_", "").lower()) if isinstance(k, int) else k.replace("SPAN_KIND_", "").lower()
                    code = (sp.get("status") or {}).get("code")
                    tags = [{"key": "span.kind", "value": k}] + ([{"key": "error", "value": True}] if code in (2, "STATUS_CODE_ERROR") else [])
                    start, end = int(sp["startTimeUnixNano"]), int(sp["endTimeUnixNano"])
                    t["spans"].append({"spanID": sp["spanId"], "operationName": sp["name"], "processID": svc, "startTime": start // 1000,
                                       "duration": (end - start) // 1000, "tags": tags,
                                       "references": [{"refType": "CHILD_OF", "spanID": sp["parentSpanId"]}] if sp.get("parentSpanId") else []})
    return list(traces.values())


def fetch(base_url: str, service: str, operation: str | None, lookback: str = "1h", limit: int = 200) -> list[dict]:
    """Jaeger's internal API (/api/traces) if it has one, else the stable v3 API (/api/v3/traces, Jaeger 2.x)."""
    base = base_url.rstrip("/")
    params = {"service": service, "lookback": lookback, "limit": limit, **({"operation": operation} if operation else {})}
    r = httpx.get(f"{base}/api/traces", params=params, timeout=60)
    if r.status_code != 404:
        r.raise_for_status()
        return r.json().get("data") or []
    now = datetime.now(timezone.utc)
    q = {"query.service_name": service, "query.start_time_min": (now - timedelta(seconds=_lookback_s(lookback))).isoformat().replace("+00:00", "Z"),
         "query.start_time_max": now.isoformat().replace("+00:00", "Z"), **({"query.operation_name": operation} if operation else {})}
    for depth in ("query.search_depth", "query.num_traces"):  # renamed across Jaeger 2.x versions
        r = httpx.get(f"{base}/api/v3/traces", params={**q, depth: limit}, timeout=60)
        if r.status_code == 404:  # v3 answers 404 when nothing matched
            return []
        if r.status_code != 400:
            break
    r.raise_for_status()
    return otlp_to_legacy(_json_objects(r.text))


def traffic_shape(traces: list[dict], service: str, operation: str | None) -> dict:
    roots, starts, errors = [], [], 0
    downstream: dict[str, list[float]] = defaultdict(list)
    for t in traces:
        procs = {k: v.get("serviceName") for k, v in (t.get("processes") or {}).items()}
        spans = t.get("spans", [])
        mine = [s for s in spans if procs.get(s.get("processID")) == service
                and (operation is None or s.get("operationName") == operation) and _tags(s).get("span.kind") == "server"]
        for s in mine:
            roots.append(s["duration"] / 1000)
            starts.append(s["startTime"] / 1e6)
            tg = _tags(s)
            if tg.get("error") in (True, "true") or tg.get("otel.status_code") == "ERROR":
                errors += 1
            # direct and nested client calls made while serving this request, by downstream operation
            ids = {s["spanID"]}
            for c in sorted(spans, key=lambda x: x["startTime"]):
                parent = next((r["spanID"] for r in c.get("references", []) if r.get("refType") == "CHILD_OF"), None)
                if parent in ids and procs.get(c.get("processID")) == service:
                    ids.add(c["spanID"])
                    if _tags(c).get("span.kind") == "client":
                        downstream[c["operationName"]].append(c["duration"] / 1000)
    if not roots:
        return {"events": 0, "source": "jaeger"}
    span_s = max(max(starts) - min(starts), 1.0)
    return {
        "source": "jaeger", "events": len(roots),
        "first": datetime.fromtimestamp(min(starts), timezone.utc).isoformat(),
        "last": datetime.fromtimestamp(max(starts), timezone.utc).isoformat(),
        "mean_rps": round(len(roots) / span_s, 3),
        "latency_ms": {"p50": _pct(roots, .5), "p95": _pct(roots, .95), "max": round(max(roots), 1)},
        "error_rate": round(errors / len(roots), 4),
        "downstream_ms": {op: {"calls": len(v), "p50": _pct(v, .5), "p95": _pct(v, .95), "mean": round(statistics.mean(v), 1)}
                          for op, v in sorted(downstream.items(), key=lambda kv: -statistics.mean(kv[1]))},
    }
