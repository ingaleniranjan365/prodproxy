"""Generate the Grafana dashboards (as code) into stack/config/grafana/dashboards/. Grafana picks changes up in ~10 s.

    python3 stack/dashboards.py

Latency panels show exemplars: dots for individual requests, each carrying its trace id. Hover for details, click
"Open trace in Jaeger" for that request's waterfall.
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "config" / "grafana" / "dashboards"
DS = {"type": "prometheus", "uid": "prom"}
RI = "$__rate_interval"
SM = "traces_span_metrics_duration_milliseconds_bucket"
CALLS = "traces_span_metrics_calls_total"


def q(expr, legend="", exemplar=False, ref="A"):
    return {"refId": ref, "datasource": DS, "expr": expr, "legendFormat": legend, "exemplar": exemplar, "range": True}


def p(pct, sel, by=""):
    return f'histogram_quantile({pct}, sum by (le{", " + by if by else ""}) (rate({SM}{{{sel}}}[{RI}])))'


def ts(title, targets, unit="ms", w=12, h=8, desc="", stack=False, min0=True):
    return {"type": "timeseries", "title": title, "description": desc, "datasource": DS, "targets": targets,
            "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0 if min0 else None,
                                         "custom": {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 10, "showPoints": "never",
                                                    "stacking": {"mode": "normal" if stack else "none"}}}, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi", "sort": "desc"}}}


def stat(title, expr, unit="none", w=6, h=4, desc="", thresholds=None):
    return {"type": "stat", "title": title, "description": desc, "datasource": DS, "targets": [q(expr)], "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]}}},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area", "textMode": "value"}}


def row(title):
    return {"type": "row", "title": title, "collapsed": False, "gridPos": {"w": 24, "h": 1}, "panels": []}


def layout(panels):
    x = y = rowh = 0
    for pn in panels:
        g = pn["gridPos"]
        if pn["type"] == "row" or x + g["w"] > 24:
            y += rowh; x = 0; rowh = 0
        g["x"], g["y"] = x, y
        if pn["type"] == "row":
            y += 1; continue
        x += g["w"]; rowh = max(rowh, g["h"])
    for i, pn in enumerate(panels, 1):
        pn["id"] = i
    return panels


def dashboard(uid, title, panels, desc=""):
    return {"uid": uid, "title": title, "description": desc, "tags": ["prodproxy", "match-me"], "timezone": "browser",
            "schemaVersion": 41, "refresh": "15s", "time": {"from": "now-30m", "to": "now"}, "editable": True,
            "links": [{"title": "Jaeger", "type": "link", "url": "http://127.0.0.1:16686", "targetBlank": True},
                      {"title": "All prodproxy dashboards", "type": "dashboards", "tags": ["prodproxy"], "asDropdown": True}],
            "panels": layout(panels)}


GW, LAB, WK = 'service_name="match-gateway"', 'service_name="slm-lab"', 'service_name="explain-worker"'
SITE = f'{GW},span_name="POST /match"'
ASYNC = f'{GW},span_name="POST /api/match"'

overview = dashboard("matchme-overview", "Match me: requests end to end", [
    stat("Matches / min", f'sum(rate({CALLS}{{{GW},span_kind="SPAN_KIND_SERVER",span_name=~"POST /match|POST /api/match"}}[{RI}])) * 60', "none"),
    stat("Explained / min", f'sum(rate({CALLS}{{{WK},span_name="explain"}}[{RI}])) * 60', "none"),
    stat("p95 score (async API)", p(0.95, ASYNC), "ms", thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 2000}, {"color": "red", "value": 5000}]),
    stat("Errors / min", f'sum(rate({CALLS}{{status_code="STATUS_CODE_ERROR",service_name!="jaeger"}}[{RI}])) * 60 or vector(0)', "none",
         thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
    row("Latency, with exemplars (dots are single requests: hover, then open the trace)"),
    ts("Website call: POST /match (score + waits for the explanation)",
       [q(p(0.5, SITE), "p50", ref="A"), q(p(0.95, SITE), "p95", True, "B"), q(p(0.99, SITE), "p99", ref="C")],
       desc="End to end as the visitor feels it. Includes Kafka and text generation."),
    ts("Async API: POST /api/match (score only)",
       [q(p(0.5, ASYNC), "p50", ref="A"), q(p(0.95, ASYNC), "p95", True, "B"), q(p(0.99, ASYNC), "p99", ref="C")],
       desc="Returns as soon as the score head answers; the explanation follows via Kafka."),
    ts("Where the time goes (p95 by step)",
       [q(p(0.95, 'span_name=~"slm /score|slm /generate|retrieve|postprocess|explain|match.requested publish|match.explained process"', "span_name"),
          "{{span_name}}", True)], w=24, h=9,
       desc="slm /score and slm /generate are the calls to the SLM server (on GCP, or the stub)."),
    row("Throughput"),
    ts("Requests / min by service (server spans)",
       [q(f'sum by (service_name) (rate({CALLS}{{span_kind="SPAN_KIND_SERVER",service_name!="jaeger"}}[{RI}])) * 60', "{{service_name}}")], unit="none"),
    ts("Kafka: messages / min",
       [q(f'sum by (span_name) (rate({CALLS}{{span_kind=~"SPAN_KIND_PRODUCER",service_name!="jaeger"}}[{RI}])) * 60', "{{span_name}}"),
        q(f'max by (topic) (kafka_consumer_records_lag_max{{{GW}}})', "gateway consumer lag {{topic}}", ref="B")], unit="none"),
    row("Database calls (match-gateway → Postgres)"),
    ts("p95 by statement", [q(p(0.95, f'{GW},span_kind="SPAN_KIND_CLIENT",span_name=~"(INSERT|UPDATE|SELECT).*"', "span_name"), "{{span_name}}", True)]),
    ts("Statements / min", [q(f'sum by (span_name) (rate({CALLS}{{{GW},span_kind="SPAN_KIND_CLIENT",span_name=~"(INSERT|UPDATE|SELECT).*"}}[{RI}])) * 60', "{{span_name}}")], unit="none"),
], "Every match: website → Java gateway → Python → SLM server, then Kafka → Python worker → SLM server → Kafka → Java.")

jvm = dashboard("matchme-gateway-jvm", "match-gateway: JVM, HTTP and connection pool", [
    row("Connection pool (HikariCP, from the OTel Java agent)"),
    ts("Connections by state", [q('sum by (state) (db_client_connections_usage{pool_name="matchgw-pool"})', "{{state}}"),
                                 q('max(db_client_connections_max{pool_name="matchgw-pool"})', "max", ref="B")], unit="none", stack=False),
    ts("Threads waiting for a connection", [q('sum(db_client_connections_pending_requests{pool_name="matchgw-pool"})', "pending")], unit="none"),
    ts("Connection wait time p95 (exemplars)", [q('histogram_quantile(0.95, sum by (le) (rate(db_client_connections_wait_time_milliseconds_bucket{pool_name="matchgw-pool"}[$__rate_interval])))', "wait p95", True)]),
    ts("Connection use time p95 (exemplars)", [q('histogram_quantile(0.95, sum by (le) (rate(db_client_connections_use_time_milliseconds_bucket{pool_name="matchgw-pool"}[$__rate_interval])))', "held p95", True)]),
    row("HTTP server (agent's own histogram)"),
    ts("p95 by route (exemplars)", [q(f'histogram_quantile(0.95, sum by (le, http_route) (rate(http_server_request_duration_seconds_bucket{{{GW}}}[{RI}])))', "{{http_route}}", True)], unit="s"),
    ts("Active requests", [q(f'sum(http_server_active_requests{{{GW}}})', "active")], unit="none"),
    row("JVM"),
    ts("Heap used", [q(f'sum by (jvm_memory_pool_name) (jvm_memory_used_bytes{{{GW},jvm_memory_type="heap"}})', "{{jvm_memory_pool_name}}")], unit="bytes", stack=True, w=8),
    ts("GC time / s", [q(f'sum by (jvm_gc_name) (rate(jvm_gc_duration_seconds_sum{{{GW}}}[{RI}]))', "{{jvm_gc_name}}")], unit="s", w=8),
    ts("Threads and CPU", [q(f'sum(jvm_thread_count{{{GW}}})', "threads"),
                           q(f'max(jvm_cpu_recent_utilization_ratio{{{GW}}}) * 100', "cpu %", ref="B")], unit="none", w=8),
])

laptop = dashboard("matchme-laptop", "Laptop and stack: is it safe to push more load?", [
    stat("Load tests allowed", "max(laptop_guard_ok)", "none", w=6, thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]),
    stat("CPU", "max(laptop_cpu_percent)", "percent", w=6, thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 60}, {"color": "red", "value": 70}]),
    stat("Memory available", "max(laptop_memory_available_bytes)", "bytes", w=6, thresholds=[{"color": "red", "value": None}, {"color": "orange", "value": 1.5 * 2**30}, {"color": "green", "value": 3 * 2**30}]),
    stat("Stack memory (all parts)", "sum(stack_process_rss_bytes)", "bytes", w=6),
    ts("Laptop CPU %", [q("laptop_cpu_percent", "cpu"), q("laptop_load1 * 100 / 12", "load1 per core %", ref="B")], unit="percent"),
    ts("Memory available", [q("laptop_memory_available_bytes", "available")], unit="bytes"),
    ts("Memory by stack part", [q("sum by (part) (stack_process_rss_bytes)", "{{part}}")], unit="bytes", stack=True),
    ts("CPU by stack part (% of one core)", [q("sum by (part) (stack_process_cpu_percent)", "{{part}}")], unit="percent", stack=True),
])

OUT.mkdir(parents=True, exist_ok=True)
for d in (overview, jvm, laptop):
    (OUT / f"{d['uid']}.json").write_text(json.dumps(d, indent=1))
    print("wrote", d["uid"])
