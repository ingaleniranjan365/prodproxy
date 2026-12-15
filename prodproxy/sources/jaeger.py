"""Production traffic shape from traces, when traces are the best signal there is (no request logs).

Reads Jaeger's query API (the same one the Jaeger UI uses) for one service operation and returns the shape prodproxy
needs: rate, latency percentiles, error rate, and which downstream calls that operation makes and how long each takes.
The downstream breakdown is what lets prodproxy narrow a slow request down to one dependency."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timezone

import httpx


def _tags(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))], 1)


def fetch(base_url: str, service: str, operation: str | None, lookback: str = "1h", limit: int = 200) -> list[dict]:
    params = {"service": service, "lookback": lookback, "limit": limit}
    if operation:
        params["operation"] = operation
    r = httpx.get(f"{base_url.rstrip('/')}/api/traces", params=params, timeout=60)
    r.raise_for_status()
    return r.json().get("data") or []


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
