"""A small, searchable trace store.

Receives OpenTelemetry traces over OTLP/HTTP (protobuf or JSON) on /v1/traces, keeps spans in SQLite, and serves
a UI to search traces, see the latency distribution, open a waterfall, and start configurable load.

    prodproxy traces --db .prodproxy/traces.db --port 4318 --answers examples/slm-lab.answers.yaml
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from google.protobuf.json_format import Parse
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from .loadgen import LoadSpec, LoadStatus, run_in_background

SCHEMA = """
create table if not exists spans (
  trace_id text, span_id text, parent_id text, service text, name text, kind integer,
  start_ns integer, end_ns integer, dur_ms real, status integer, attrs text,
  primary key (trace_id, span_id));
create index if not exists spans_trace on spans(trace_id);
create index if not exists spans_root on spans(parent_id, start_ns);
create index if not exists spans_name on spans(service, name);
"""
KINDS = {0: "unspecified", 1: "internal", 2: "server", 3: "client", 4: "producer", 5: "consumer"}


def _val(v):
    which = v.WhichOneof("value")
    if which == "array_value":
        return [_val(x) for x in v.array_value.values]
    if which == "kvlist_value":
        return {kv.key: _val(kv.value) for kv in v.kvlist_value.values}
    return getattr(v, which) if which else None


def create_app(db_path: Path, load_defaults: dict | None = None) -> FastAPI:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    con = sqlite3.connect(db_path, check_same_thread=False)
    con.executescript(SCHEMA)
    app = FastAPI(title="prodproxy trace store")
    load_status = LoadStatus()

    @app.post("/v1/traces")
    async def ingest(request: Request):
        body = await request.body()
        req = ExportTraceServiceRequest()
        if "json" in request.headers.get("content-type", ""):
            Parse(body.decode(), req)
        else:
            req.ParseFromString(body)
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
        return {}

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

    return app
