"""A small, searchable trace store.

Receives OpenTelemetry traces and logs over OTLP/HTTP (protobuf or JSON) on /v1/traces and /v1/logs, keeps spans and
log records in SQLite (log records linked to their trace and span), and serves a UI to search traces, see the latency
distribution, open a waterfall, and start configurable load.

    prodproxy traces --db .prodproxy/traces.db --port 4318 --answers examples/slm-lab.answers.yaml

It can also read the spans from Kafka instead of (or as well as) receiving them: with PRODPROXY_KAFKA=<bootstrap> it
consumes the `otlp_spans` topic (OTLP protobuf, what the Collector's kafka exporter writes) as its own consumer group,
so prodproxy sees every span the observability pipeline sees, at its own pace, without touching that pipeline.
"""
from __future__ import annotations

import json
import gzip
import os
import sqlite3
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from google.protobuf.json_format import Parse
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from . import logtemplates as lt

from .loadgen import LoadSpec, LoadStatus, run_in_background

SCHEMA = """
create table if not exists spans (
  trace_id text, span_id text, parent_id text, service text, name text, kind integer,
  start_ns integer, end_ns integer, dur_ms real, status integer, attrs text,
  primary key (trace_id, span_id));
create index if not exists spans_trace on spans(trace_id);
create index if not exists spans_root on spans(parent_id, start_ns);
create index if not exists spans_name on spans(service, name);
create table if not exists logs (
  ts_ns integer, service text, level text, body text, trace_id text, span_id text, attrs text);
create index if not exists logs_ts on logs(ts_ns);
create index if not exists logs_trace on logs(trace_id);
"""
CONTEXT_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>prodproxy · context</title><style>
:root{--bg:#f4f6fa;--surface:#fff;--ink:#131a33;--ink-2:#55607a;--line:#dde2ec;--accent:#2b4ce0;--mono:ui-monospace,Menlo,Consolas,monospace}
@media (prefers-color-scheme: dark){:root{--bg:#0d1226;--surface:#161d3a;--ink:#edf1fb;--ink-2:#a5aecb;--line:#2a3360;--accent:#8a9fff;color-scheme:dark}}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,sans-serif}
header{display:flex;justify-content:space-between;align-items:center;padding:12px 20px;background:var(--surface);border-bottom:1px solid var(--line)}
header a{color:var(--accent);font:13px var(--mono);margin-left:14px;text-decoration:none}
article{max-width:980px;margin:20px auto;padding:20px 28px;background:var(--surface);border:1px solid var(--line);border-radius:12px}
h1{font-size:26px}h2{font-size:18px;margin-top:28px;border-top:1px solid var(--line);padding-top:16px}
a{color:var(--accent)}code{font:13px var(--mono);background:var(--bg);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}
pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:12px;overflow:auto;max-height:420px}pre code{background:none;padding:0}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}th{font:600 12px var(--mono);color:var(--ink-2)}
</style><header><b>prodproxy · context</b><span><a href="/">Traces</a><a href="/context">Context</a></span></header><article>{{body}}</article></html>"""
KINDS = {0: "unspecified", 1: "internal", 2: "server", 3: "client", 4: "producer", 5: "consumer"}


def _val(v):
    which = v.WhichOneof("value")
    if which == "array_value":
        return [_val(x) for x in v.array_value.values]
    if which == "kvlist_value":
        return {kv.key: _val(kv.value) for kv in v.kvlist_value.values}
    return getattr(v, which) if which else None


def _kafka_tap(store) -> None:
    """Consume OTLP spans from Kafka (group `prodproxy`) into the same store the HTTP receiver fills."""
    from confluent_kafka import Consumer
    topic = os.getenv("PRODPROXY_KAFKA_TOPIC", "otlp_spans")
    c = Consumer({"bootstrap.servers": os.environ["PRODPROXY_KAFKA"], "group.id": os.getenv("PRODPROXY_KAFKA_GROUP", "prodproxy"),
                  "auto.offset.reset": "earliest", "enable.auto.commit": True})
    c.subscribe([topic])
    n = 0
    while True:
        for m in c.consume(num_messages=100, timeout=1.0):
            if m.error():
                continue
            req = ExportTraceServiceRequest()
            try:
                req.ParseFromString(m.value())
                n += store(req)
            except Exception as e:      # a bad message must not stop the tap
                print(json.dumps({"tap": "skip", "error": str(e)[:200]}))
        if n and n % 1000 < 100:
            print(json.dumps({"tap": topic, "spans": n}), flush=True)


def create_app(db_path: Path, load_defaults: dict | None = None) -> FastAPI:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    con = sqlite3.connect(db_path, check_same_thread=False)
    con.executescript(SCHEMA)
    app = FastAPI(title="prodproxy trace store")
    load_status = LoadStatus()

    def store(req: ExportTraceServiceRequest) -> int:
        rows = []
        for rs in req.resource_spans:
            res = {kv.key: _val(kv.value) for kv in rs.resource.attributes}
            service = res.get("service.name", "unknown")
            for ss in rs.scope_spans:
                for sp in ss.spans:
                    attrs = {kv.key: _val(kv.value) for kv in sp.attributes}
                    rows.append((sp.trace_id.hex(), sp.span_id.hex(), sp.parent_span_id.hex() or None, service, sp.name, sp.kind,
                                 sp.start_time_unix_nano, sp.end_time_unix_nano, (sp.end_time_unix_nano - sp.start_time_unix_nano) / 1e6,
                                 sp.status.code, json.dumps(attrs, default=str)))
        with lock:
            con.executemany("insert or replace into spans values (?,?,?,?,?,?,?,?,?,?,?)", rows)
            con.commit()
        return len(rows)

    def store_logs(req: ExportLogsServiceRequest) -> int:
        rows = []
        for rl in req.resource_logs:
            res = {kv.key: _val(kv.value) for kv in rl.resource.attributes}
            service = res.get("service.name", "unknown")
            for sl in rl.scope_logs:
                for lr in sl.log_records:
                    body = _val(lr.body)
                    attrs = {kv.key: _val(kv.value) for kv in lr.attributes}
                    rows.append((lr.time_unix_nano or lr.observed_time_unix_nano, service,
                                 lt.level(lr.severity_text or lr.severity_number), body if isinstance(body, str) else json.dumps(body, default=str),
                                 lr.trace_id.hex() or None, lr.span_id.hex() or None, json.dumps(attrs, default=str)))
        with lock:
            con.executemany("insert into logs values (?,?,?,?,?,?,?)", rows)
            con.commit()
        return len(rows)

    async def _decode(request: Request, req):
        body = await request.body()
        if request.headers.get("content-encoding", "") == "gzip":
            body = gzip.decompress(body)
        if "json" in request.headers.get("content-type", ""):
            Parse(body.decode(), req)
        else:
            req.ParseFromString(body)
        return req

    @app.post("/v1/traces")
    async def ingest(request: Request):
        store(await _decode(request, ExportTraceServiceRequest()))
        return {}

    @app.post("/v1/logs")
    async def ingest_logs(request: Request):
        store_logs(await _decode(request, ExportLogsServiceRequest()))
        return {}

    @app.post("/v1/metrics")
    async def drop():
        """SDKs that export everything to one endpoint (e.g. Go with otelc) also send metrics here.
        Accept and drop them, so the service doesn't log export errors that look like its own failures."""
        return {}

    if os.getenv("PRODPROXY_KAFKA"):
        threading.Thread(target=_kafka_tap, args=(store,), daemon=True, name="kafka-tap").start()

    @app.get("/api/services")
    def services():
        with lock:
            return [{"service": s, "name": n, "spans": c} for s, n, c in
                    con.execute("select service, name, count(*) from spans group by 1, 2 order by 3 desc").fetchall()]

    @app.get("/api/traces")
    def search(service: str = "", name: str = "", min_ms: float = 0, q: str = "", errors: bool = False, limit: int = 100):
        """Search root spans; `q` matches any span's name or attributes in the trace."""
        sql = ["select r.trace_id, r.service, r.name, r.start_ns, r.dur_ms, r.status,",
               " (select count(*) from spans s where s.trace_id = r.trace_id) as n,",
               " (select max(status) from spans s where s.trace_id = r.trace_id) as worst",
               " from spans r where r.parent_id is null"]
        args: list = []
        if service:
            sql.append(" and r.service = ?"); args.append(service)
        if name:
            sql.append(" and r.name like ?"); args.append(f"%{name}%")
        if min_ms:
            sql.append(" and r.dur_ms >= ?"); args.append(min_ms)
        if q:
            sql.append(" and exists (select 1 from spans s where s.trace_id = r.trace_id and (s.name like ? or s.attrs like ?))"); args += [f"%{q}%", f"%{q}%"]
        if errors:
            sql.append(" and exists (select 1 from spans s where s.trace_id = r.trace_id and s.status = 2)")
        sql.append(" order by r.start_ns desc limit ?"); args.append(min(limit, 1000))
        with lock:
            rows = con.execute("".join(sql), args).fetchall()
            durs = [d for (d,) in con.execute("select dur_ms from spans where parent_id is null order by start_ns desc limit 2000")]
        return {"traces": [{"trace_id": t, "service": s, "name": n, "start_ns": st, "dur_ms": round(d, 1), "spans": c, "error": w == 2}
                           for t, s, n, st, d, _, c, w in rows],
                "root_durations_ms": durs}

    @app.get("/api/logs")
    def logs(trace_id: str = "", level: str = "", q: str = "", service: str = "", since_ns: int = 0, limit: int = 200):
        """The replica's log records, newest first; with trace_id, that trace's lines in time order."""
        sql, args = ["select ts_ns, service, level, body, trace_id, span_id, attrs from logs where ts_ns >= ?"], [since_ns]
        if trace_id:
            sql.append(" and trace_id = ?"); args.append(trace_id)
        if level:
            sql.append(" and level = ?"); args.append(lt.level(level))
        if q:
            sql.append(" and body like ?"); args.append(f"%{q}%")
        if service:
            sql.append(" and service = ?"); args.append(service)
        sql.append(" order by ts_ns asc limit ?" if trace_id else " order by ts_ns desc limit ?"); args.append(min(limit, 2000))
        with lock:
            rows = con.execute("".join(sql), args).fetchall()
        return [{"ts_ns": t, "service": s, "level": lv, "body": b, "trace_id": tr, "span_id": sp, "attrs": json.loads(a or "{}")}
                for t, s, lv, b, tr, sp, a in rows]

    @app.get("/api/traces/{trace_id}")
    def trace(trace_id: str):
        with lock:
            rows = con.execute("select span_id, parent_id, service, name, kind, start_ns, dur_ms, status, attrs from spans where trace_id = ? order by start_ns",
                               (trace_id,)).fetchall()
        if not rows:
            raise HTTPException(404, "no such trace")
        return [{"span_id": a, "parent_id": b, "service": c, "name": d, "kind": KINDS.get(e, e), "start_ns": f, "dur_ms": round(g, 2),
                 "status": h, "attrs": json.loads(i)} for a, b, c, d, e, f, g, h, i in rows]

    @app.get("/api/load")
    def load_get():
        return {**load_status.summary(), "defaults": load_defaults or {}}

    @app.post("/api/load")
    async def load_start(request: Request):
        if load_status.running:
            raise HTTPException(409, "a load run is already going")
        body = {**(load_defaults or {}), **(await request.json())}
        spec = LoadSpec(**{k: v for k, v in body.items() if k in LoadSpec.__dataclass_fields__})
        load_status.__init__()
        run_in_background(spec, load_status)
        return load_status.summary()

    @app.delete("/api/load")
    def load_stop():
        load_status.running = False
        return load_status.summary()

    @app.get("/", response_class=HTMLResponse)
    def ui():
        return (Path(__file__).parent / "ui.html").read_text()

    @app.get("/context", response_class=HTMLResponse)
    def context_page():
        """CONTEXT.md from the last prodproxy run, rendered."""
        import markdown
        f = db_path.parent / "CONTEXT.md"
        body = markdown.markdown(f.read_text(), extensions=["tables", "fenced_code"]) if f.exists() else "<p>No CONTEXT.md yet. Run <code>prodproxy run</code>.</p>"
        return CONTEXT_PAGE.replace("{{body}}", body)

    return app
