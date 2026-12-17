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


_KEEP_ATTRS = {"rpc.service", "rpc.method", "rpc.grpc.status_code", "server.address", "server.port", "net.peer.name",
               "http.response.status_code", "http.status_code", "error.type"}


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
                    st = sp.get("status") or {}
                    code = st.get("code")
                    tags = [{"key": "span.kind", "value": k}] + ([{"key": "error", "value": True}] if code in (2, "STATUS_CODE_ERROR") else [])
                    if st.get("message"):
                        tags.append({"key": "otel.status_description", "value": st["message"]})
                    for a in sp.get("attributes", []):  # the few attributes that say which dependency and how it answered
                        if a["key"] in _KEEP_ATTRS:
                            tags.append({"key": a["key"], "value": next(iter(a.get("value", {}).values()), None)})
                    start, end = int(sp["startTimeUnixNano"]), int(sp["endTimeUnixNano"])
                    t["spans"].append({"spanID": sp["spanId"], "operationName": sp["name"], "processID": svc, "startTime": start // 1000,
                                       "duration": (end - start) // 1000, "tags": tags,
                                       "references": [{"refType": "CHILD_OF", "spanID": sp["parentSpanId"]}] if sp.get("parentSpanId") else []})
    return list(traces.values())


def fetch(base_url: str, service: str, operation: str | None, lookback: str = "1h", limit: int = 200) -> list[dict]:
    """Like _fetch_once, but a Jaeger that errors or times out on a big query (its in-memory store under load does)
    gets asked again for fewer traces, then for a shorter window, before giving up."""
    tries = [(lookback, limit), (lookback, max(limit // 4, 50)), (f"{max(_lookback_s(lookback) // 3, 600)}s", max(limit // 4, 50))]
    for i, (lb, lim) in enumerate(tries):
        try:
            return _fetch_once(base_url, service, operation, lb, lim)
        except (httpx.HTTPStatusError, httpx.TimeoutException) as e:
            server_side = isinstance(e, httpx.TimeoutException) or e.response.status_code >= 500
            if not server_side or i == len(tries) - 1:
                raise
    return []


def _fetch_once(base_url: str, service: str, operation: str | None, lookback: str = "1h", limit: int = 200) -> list[dict]:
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


def _is_error(tg: dict) -> bool:
    return tg.get("error") in (True, "true") or tg.get("otel.status_code") == "ERROR"


def dependency_profile(traces: list[dict], service: str, bucket_s: int = 30) -> dict:
    """How each downstream dependency of `service` behaved over time, from its client spans (any root, so background jobs count).

    For every client operation: per time bucket, calls, error rate and latency percentiles; a healthy baseline; and
    incidents, i.e. runs of buckets where the dependency was down (most calls failed) or slow (p95 far above baseline).
    This is what lets a replica go through the same dependency failure later, without the outage happening live."""
    calls: dict[str, dict[str, tuple]] = defaultdict(dict)
    for t in traces:
        procs = {k: v.get("serviceName") for k, v in (t.get("processes") or {}).items()}
        for sp in t.get("spans", []):
            tg = _tags(sp)
            if procs.get(sp.get("processID")) != service or tg.get("span.kind") != "client":
                continue
            why = tg.get("otel.status_description") or (f"grpc status {tg['rpc.grpc.status_code']}" if tg.get("rpc.grpc.status_code") not in (None, 0, "0") else None)
            calls[sp["operationName"]][sp["spanID"]] = (sp["startTime"] / 1e6, sp["duration"] / 1000, _is_error(tg), why,
                                                        tg.get("server.address") or tg.get("net.peer.name") or tg.get("rpc.service"))
    out = {}
    for op, by_id in calls.items():
        rows = sorted(by_id.values())
        t0 = rows[0][0]
        buckets: dict[int, list] = defaultdict(list)
        for r in rows:
            buckets[int((r[0] - t0) // bucket_s)].append(r)
        series = []
        for b in sorted(buckets):
            rs = buckets[b]
            lat = [r[1] for r in rs]
            errs = [r for r in rs if r[2]]
            series.append({"start": datetime.fromtimestamp(t0 + b * bucket_s, timezone.utc).isoformat(timespec="seconds"),
                           "calls": len(rs), "error_rate": round(len(errs) / len(rs), 3), "p50_ms": _pct(lat, .5), "p95_ms": _pct(lat, .95)})
        healthy = [r[1] for r in rows if not r[2]]
        base = _pct(healthy, .5) if healthy else None
        incidents, cur = [], None
        for b in sorted(buckets):
            rs = buckets[b]
            err_rate = sum(r[2] for r in rs) / len(rs)
            p95 = _pct([r[1] for r in rs], .95) or 0
            mode = "down" if err_rate >= 0.5 else ("slow" if base and p95 >= max(5 * base, base + 1000) else None)
            if mode and cur and cur["mode"] == mode and b == cur["last_bucket"] + 1:
                cur["rows"] += rs
                cur["last_bucket"] = b
            elif mode:
                cur = {"mode": mode, "rows": list(rs), "last_bucket": b}
                incidents.append(cur)
            else:
                cur = None
        out_inc = []
        for inc in incidents:
            rs = inc["rows"]
            bad = [r for r in rs if r[2]] if inc["mode"] == "down" else rs
            first, last = min(r[0] for r in bad), max(r[0] + r[1] / 1000 for r in bad)
            reasons = sorted({r[3] for r in bad if r[3]})
            out_inc.append({
                "mode": inc["mode"],
                "start": datetime.fromtimestamp(first, timezone.utc).isoformat(timespec="seconds"),
                "end": datetime.fromtimestamp(last, timezone.utc).isoformat(timespec="seconds"),
                "duration_s": round(max(last - first, bucket_s / 2), 1),
                "calls": len(rs), "failed": sum(r[2] for r in rs),
                # down: how long a failing call took before it failed; slow: the latency to add
                "fail_after_ms": _pct([r[1] for r in rs if r[2]], .5) if inc["mode"] == "down" else None,
                "latency_ms": _pct([r[1] for r in rs], .5) if inc["mode"] == "slow" else None,
                "errors": reasons[:3],
            })
        out[op] = {"calls": len(rows), "peer": next((r[4] for r in rows if r[4]), None), "healthy_p50_ms": base,
                   "bucket_s": bucket_s, "series": series, "incidents": out_inc}
    return out


def incident_summary(profile: dict) -> list[str]:
    """One line per recorded dependency incident, for CONTEXT.md."""
    lines = []
    for op, p in sorted(profile.items()):
        for i in p.get("incidents", []):
            how = (f"calls failed after ~{i['fail_after_ms']} ms" if i["mode"] == "down" else f"calls took ~{i['latency_ms']} ms (healthy p50 {p['healthy_p50_ms']} ms)")
            why = f": {'; '.join(i['errors'])}" if i.get("errors") else ""
            lines.append(f"{op} was {i['mode']} from {i['start']} to {i['end']} (~{i['duration_s']} s, {i['failed']}/{i['calls']} calls failed); {how}{why}")
    return lines
