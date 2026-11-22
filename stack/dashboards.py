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


GW, LAB = 'service_name="match-gateway"', 'service_name="slm-lab"'
SITE = f'{GW},span_name="POST /match"'
ASK = f'{GW},span_name="POST /ask"'

overview = dashboard("matchme-overview", "Match me: requests end to end", [
    stat("Matches / min", f'sum(rate({CALLS}{{{SITE},span_kind="SPAN_KIND_SERVER"}}[{RI}])) * 60', "none"),
    stat("Questions / min", f'sum(rate({CALLS}{{{ASK},span_kind="SPAN_KIND_SERVER"}}[{RI}])) * 60', "none"),
    stat("p95 match", p(0.95, SITE), "ms", thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 8000}, {"color": "red", "value": 15000}]),
    stat("Errors / min", f'sum(rate({CALLS}{{status_code="STATUS_CODE_ERROR",service_name!="jaeger"}}[{RI}])) * 60 or vector(0)', "none",
         thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
    row("Latency, with exemplars (dots are single requests: hover, then open the trace)"),
    ts("Match: POST /match (score and explanation in parallel)",
       [q(p(0.5, SITE), "p50", ref="A"), q(p(0.95, SITE), "p95", True, "B"), q(p(0.99, SITE), "p99", ref="C")],
       desc="End to end as the visitor feels it: the slower of the score and the explanation, plus retrieval and postprocessing."),
    ts("Ask: POST /ask",
       [q(p(0.5, ASK), "p50", ref="A"), q(p(0.95, ASK), "p95", True, "B"), q(p(0.99, ASK), "p99", ref="C")],
       desc="Written and declined answers return in milliseconds; only questions the model answers take seconds."),
    ts("Where the time goes (p95 by step)",
       [q(p(0.95, 'span_name=~"slm /score|slm /generate|slm /ask|POST /score|POST /generate|POST /ask|retrieve|ask.retrieve|postprocess|Quota.take"', "service_name, span_name"),
          "{{service_name}}: {{span_name}}", True)], w=24, h=9,
       desc="slm /* are slm-lab's calls to the SLM server; POST /* on slm-server are the model's own time."),
    row("Throughput"),
    ts("Requests / min by service (server spans)",
       [q(f'sum by (service_name) (rate({CALLS}{{span_kind="SPAN_KIND_SERVER",service_name!="jaeger"}}[{RI}])) * 60', "{{service_name}}")], unit="none"),
    ts("Ask answers by route / min",
       [q(f'sum by (ask_route) (rate({CALLS}{{{LAB},span_name="POST /v2/ask",span_kind="SPAN_KIND_SERVER"}}[{RI}])) * 60', "{{ask_route}}")], unit="none",
       desc="written / declined / not-written need no model; model and fallback do."),
    row("Database calls on the request path (the daily cap)"),
    ts("p95 by statement", [q(p(0.95, f'{GW},span_kind="SPAN_KIND_CLIENT",span_name=~"(INSERT|UPDATE|SELECT).*"', "span_name"), "{{span_name}}", True)]),
    ts("Statements / min", [q(f'sum by (span_name) (rate({CALLS}{{{GW},span_kind="SPAN_KIND_CLIENT",span_name=~"(INSERT|UPDATE|SELECT).*"}}[{RI}])) * 60', "{{span_name}}")], unit="none"),
], "Every request: edge → Java gateway → Python → SLM server, synchronous. Kafka only carries what happens after the answer.")

pipelines = dashboard("matchme-pipelines", "Match me: async pipelines (Kafka)", [
    stat("Interactions published / min", f'sum(rate({CALLS}{{{GW},span_kind="SPAN_KIND_PRODUCER"}}[{RI}])) * 60 or vector(0)', "none"),
    stat("dataset-sink lag", 'sum(kafka_consumer_group_lag_sum_ratio{group="dataset-sink"}) or vector(0)', "none",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 100}, {"color": "red", "value": 1000}]),
    stat("shadow-scorer lag", 'sum(kafka_consumer_group_lag_sum_ratio{group="shadow-scorer"}) or vector(0)', "none",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 50}, {"color": "red", "value": 500}]),
    stat("Band agreement (candidate vs live)", 'sum(rate(shadow_band_comparisons_total{agree="true"}[30m])) / sum(rate(shadow_band_comparisons_total[30m]))', "percentunit"),
    row("Consumer lag: how far behind each reader is (messages)"),
    ts("matchme.interactions", [q('sum by (group) (kafka_consumer_group_lag_sum_ratio{topic="matchme.interactions"})', "{{group}}")], unit="none",
       desc="Lag here never slows a visitor: these readers are off the request path. It only delays the dataset and the shadow results."),
    ts("otlp_spans (telemetry)", [q('sum by (group) (kafka_consumer_group_lag_sum_ratio{topic="otlp_spans"})', "{{group}}")], unit="none",
       desc="otel-ingest feeds Jaeger and the span metrics; prodproxy reads the same spans for its own analysis."),
    row("Shadow scoring: would the candidate model (1.5B score head) agree with the live one (0.5B)?"),
    ts("|candidate - live| score, p50 and p90", [
        q('histogram_quantile(0.5, sum by (le) (rate(shadow_score_delta_points_bucket[15m])))', "p50"),
        q('histogram_quantile(0.9, sum by (le) (rate(shadow_score_delta_points_bucket[15m])))', "p90", ref="B")], unit="none"),
    ts("Comparisons / min by agreement", [q('sum by (agree) (rate(shadow_band_comparisons_total[5m])) * 60', "agree={{agree}}")], unit="none"),
    row("Consumers at work"),
    ts("Batch processing p95 (exemplars)", [q(p(0.95, 'span_name=~"dataset-sink batch|shadow-scorer batch"', "span_name"), "{{span_name}}", True)]),
    ts("Messages in / min", [q('sum by (topic) (rate(kafka_partition_current_offset_ratio[5m])) * 60', "{{topic}}")], unit="none"),
], "Everything Kafka carries: one event per answered request, consumed later by the dataset sink and the shadow scorer; and every span, between the two Collectors.")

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
for d in (overview, jvm, laptop, pipelines):
    (OUT / f"{d['uid']}.json").write_text(json.dumps(d, indent=1))
    print("wrote", d["uid"])
