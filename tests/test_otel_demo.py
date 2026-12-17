"""Checks for the pieces added for gRPC services in containers (OpenTelemetry demo checkout). Run: uv run python tests/test_otel_demo.py"""
import json, os, socket, sys, tempfile, threading
from pathlib import Path
_bin = Path(tempfile.mkdtemp())  # a fake `podman port` that knows one container
(_bin / "podman").write_text('#!/bin/sh\n[ "$1" = port ] && [ "$2" = cart ] && echo "0.0.0.0:39169" && exit 0\necho "Error: no such container $2" >&2; exit 125\n')
(_bin / "podman").chmod(0o755)
os.environ["PATH"] = f"{_bin}:" + os.environ["PATH"]
from prodproxy.resolve import resolve, Unresolved
from prodproxy.replica import Replica, run_script_load
from prodproxy.sources import jaeger
from prodproxy.store import Store

# 1. placeholders
assert resolve("{podman_port:cart:7070}") == "127.0.0.1:39169"
assert resolve({"a": ["x {podman_port:cart:7070} -p {port}:5050"]}) == {"a": ["x 127.0.0.1:39169 -p {port}:5050"]}
try: resolve("{podman_port:nope:1}"); raise SystemExit("should fail")
except Unresolved as e: print("unresolved ok:", e)

# 2. tcp + cmd health, build/cleanup, start with JSON braces in it (old .format() would crash)
d = Path(tempfile.mkdtemp()); store = Store(d / "s.db")
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); port = srv.getsockname()[1]; srv.close()
spec = {"cwd": str(d), "port": port, "health": "tcp", "build": "echo built > built.txt",
        "cleanup": "echo cleaned >> cleanup.txt",
        "start": "python3 -c \"import socket,time,json; json.loads('{\\\"a\\\":1}'); s=socket.socket(); s.bind(('127.0.0.1',{port})); s.listen(); time.sleep(30)\"",
        "tracing": {"agent": "sdk"}}
r = Replica(spec, store, d)
assert r.up(attempts=1), (d / "replica.log").read_text()
print("tcp health ok; built:", (d / "built.txt").exists())
r.stop(); print("cleanup ran:", (d / "cleanup.txt").read_text().count("cleaned"), "times")
spec2 = {**spec, "health": "cmd: test -f built.txt", "build": "true"}
r2 = Replica(spec2, store, d); assert r2.up(attempts=1); r2.stop(); print("cmd health ok")
bad = Replica({**spec, "build": "exit 3"}, store, d); assert not bad.up(attempts=1); print("failed build stops early ok")

# 3. script load
out = run_script_load(5051, {"script": "python3 -c \"import os,json; print('noise'); print(json.dumps({'requests':4,'ok':3,'latencies_ms':[10,20,30],'errors':{'UNAVAILABLE: x':1},'rps':os.environ['RPS'],'addr':os.environ['REPLICA_ADDR'],'cart':os.environ['CART']}))\"",
                       "env": {"CART": "{podman_port:cart:7070}"}}, {"mean_rps": 0.5}, 2.0, 10, str(d))
print("script load:", out); assert out["error_rate"] == 0.25 and out["latency_ms"]["p95"] == 30
out = run_script_load(5051, {"script": "echo boom >&2; exit 1"}, {}, 1.0, 5, str(d)); assert out["requests"] == 0 and "boom" in out["script_error"]

# 4. jaeger traffic shape (legacy /api/traces JSON)
def sp(i, op, svc, kind, start, dur, parent=None, err=False):
    tags = [{"key": "span.kind", "value": kind}] + ([{"key": "error", "value": True}] if err else [])
    return {"spanID": i, "operationName": op, "processID": svc, "startTime": start, "duration": dur, "tags": tags,
            "references": [{"refType": "CHILD_OF", "spanID": parent}] if parent else []}
traces = []
for n in range(3):
    t0 = 1_800_000_000_000_000 + n * 10_000_000
    spans = [sp("s", "oteldemo.CheckoutService/PlaceOrder", "p1", "server", t0, 7_000_000, err=(n == 2)),
             sp("m", "prepareOrderItemsAndShippingQuoteFromCart", "p1", "internal", t0 + 1, 3_000_000, "s"),
             sp("c1", "oteldemo.CartService/GetCart", "p1", "client", t0 + 2, 40_000, "m"),
             sp("c2", "POST", "p1", "client", t0 + 3, 1_700_000, "m"),
             sp("c3", "oteldemo.CartService/EmptyCart", "p1", "client", t0 + 4, 1_000_000, "s"),
             sp("x", "oteldemo.CartService/GetCart", "p2", "server", t0 + 5, 13_000, "c1")]
    traces.append({"spans": spans, "processes": {"p1": {"serviceName": "checkout"}, "p2": {"serviceName": "cart"}}})
s = jaeger.traffic_shape(traces, "checkout", "oteldemo.CheckoutService/PlaceOrder")
print(json.dumps(s, indent=1)); assert s["events"] == 3 and s["latency_ms"]["p50"] == 7000 and list(s["downstream_ms"])[0] == "POST"
print("ALL OK")

# 6. a Jaeger that errors on a big query is asked again for less (fewer traces, then a shorter window)
import httpx
calls = []
real_get = httpx.get
def flaky(url, params=None, timeout=None):
    calls.append(dict(params))
    if "/api/traces" in url and "/v3/" not in url:
        return httpx.Response(404, request=httpx.Request("GET", url))
    big = params.get("query.search_depth", 0) > 300
    return httpx.Response(500 if big else 200, text="" if big else '{"result":{"resourceSpans":[]}}', request=httpx.Request("GET", url))
httpx.get = flaky
assert jaeger.fetch("http://j", "checkout", None, "6h", 1000) == []
assert [c.get("query.search_depth") for c in calls if "query.service_name" in c] == [1000, 250], calls
httpx.get = real_get
print("ALL OK (retry)")
