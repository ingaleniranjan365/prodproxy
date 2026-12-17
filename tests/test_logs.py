"""Application logs: OpenSearch through a read-only role, and the replica's own logs. Run: uv run python tests/test_logs.py"""
import base64, json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import context, logtemplates as lt
from prodproxy.approve import Gate
from prodproxy.cli import collect, leads, replica_log_summary
from prodproxy.sources import opensearch as osrc
from prodproxy.store import Store

NOW = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=1)
INC_S, INC_E = NOW - timedelta(minutes=40), NOW - timedelta(minutes=39)   # a one-minute payment outage


def docs():
    """Checkout's logs, the shape the Collector's opensearch exporter writes: orders before, the outage, and the
    'payment pending' line that keeps going after payment recovered (the bug)."""
    out, t, i = [], NOW - timedelta(minutes=60), 0
    while t < NOW:
        i += 1
        tid = f"{i:032x}"
        def d(level, body):
            return {"@timestamp": t.isoformat().replace("+00:00", "Z"), "observedTimestamp": t.isoformat(), "body": body,
                    "severity": {"text": level, "number": 9}, "traceId": tid, "spanId": f"{i:016x}",
                    "resource": {"service.name": "checkout"}}
        if INC_S <= t < INC_E:
            out.append(d("ERROR", "failed to charge card: could not charge the card: rpc error: code = Unavailable desc = name resolver error"))
        if t >= INC_S and i % 2 == 0:
            out.append(d("INFO", f"Payment gateway busy after {8000 + i % 7} ms: order 9f1c2a4e-1b2c-4d5e-8f90-{i:012x} accepted with payment pending"))
        else:
            out.append(d("INFO", f"Order placed: 9f1c2a4e-1b2c-4d5e-8f90-{i:012x}, 3 distinct items, total 41.{i % 90} USD in {300 + i % 40} ms"))
        out.append(d("INFO", "placing order"))
        t += timedelta(seconds=5)
    out.append({**out[0], "resource": {"service.name": "cart"}, "body": "cart line"})  # another service: must be filtered out
    return out


ALL = docs()
USERS = {"prodproxy": ("pp-pass", ["prodproxy_logs_reader"], False), "admin": ("admin-pass", ["all_access"], True)}


def fake(security=True):
    """A small OpenSearch: authinfo, delete_by_query (refused for read-only roles) and _search with the filters prodproxy uses."""
    def handler(req: httpx.Request):
        user = None
        if security:
            h = req.headers.get("authorization", "")
            u, _, p = base64.b64decode(h.split()[-1]).decode().partition(":") if h.startswith("Basic") else ("", "", "")
            if u not in USERS or USERS[u][0] != p:
                return httpx.Response(401, json={"error": "unauthorized"})
            user = u
        path = req.url.path
        if path == "/_plugins/_security/authinfo":
            return httpx.Response(200, json={"user_name": user, "roles": USERS[user][1], "backend_roles": []}) if security else \
                httpx.Response(400, json={"error": "no handler found for uri"})
        if path.endswith("/_delete_by_query"):
            assert json.loads(req.content)["query"]["ids"]["values"][0].startswith("prodproxy-read-only-probe-")
            if security and not USERS[user][2]:
                return httpx.Response(403, json={"error": {"type": "security_exception", "reason": "no permissions for [indices:data/write/delete/byquery]"}})
            return httpx.Response(200, json={"deleted": 0})
        if path.endswith("/_search"):
            q = json.loads(req.content)
            assert path.startswith("/otel-logs-*/")
            f = q["query"]["bool"]["filter"]
            rng = f[0]["range"]["@timestamp"]
            lo, hi = datetime.fromisoformat(rng["gte"]), datetime.fromisoformat(rng["lt"])
            svc = f[1]["match_phrase"]["resource.service.name"]
            hits = [d for d in ALL if lo <= datetime.fromisoformat(d["@timestamp"].replace("Z", "+00:00")) < hi and d["resource"]["service.name"] == svc]
            for extra in f[2:]:
                if "match_phrase" in extra:
                    hits = [d for d in hits if extra["match_phrase"]["body"].lower() in d["body"].lower()]
                else:
                    lv = {s["match"]["severity.text"] for s in extra["bool"]["should"]}
                    hits = [d for d in hits if d["severity"]["text"] in lv]
            hits.sort(key=lambda d: d["@timestamp"], reverse=True)
            return httpx.Response(200, json={"hits": {"total": {"value": len(hits)}, "hits": [{"_source": d} for d in hits[:q["size"]]]}})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


os.environ.update(PP_USER="prodproxy", PP_PASS="pp-pass", ADMIN_USER="admin", ADMIN_PASS="admin-pass")
CFG = {"mode": "opensearch", "base_url": "https://localhost:9200", "index": "otel-logs-*", "service": "checkout",
       "user_env": "PP_USER", "password_env": "PP_PASS", "insecure_tls": True, "lookback_hours": 1, "_transport": fake()}
INCIDENTS = [{"dependency": "oteldemo.PaymentService/Charge", "mode": "down", "start": INC_S.isoformat(), "end": INC_E.isoformat()}]

# 1. templates mask ids and summarise numbers
tpl, nums = lt.template("Payment gateway busy after 8003 ms: order 9f1c2a4e-1b2c-4d5e-8f90-123456789abc accepted with payment pending")
assert tpl == "Payment gateway busy after <n> ms: order <id> accepted with payment pending" and nums == [8003.0], tpl
assert lt.template("user bob@example.com from 10.0.0.1:5050")[0] == "user <email> from <ip>"

# 2. read-only login: proven, then summarised around the incident; the bug's line stays elevated after payment recovers
s = osrc.summary(CFG, INCIDENTS, now=NOW)
assert s["read_only_verified"] and s["signed_in_as"]["user"] == "prodproxy", s
assert s["errors_and_warnings"]["total"] == 12 and s["errors_and_warnings"]["templates"][0]["level"] == "ERROR"
spk = s["around_incidents"][0]["spiking_templates"]
pending = [t for t in spk if "payment pending" in t["template"]][0]
assert pending["still_elevated_after"] and pending["numbers"]["n1"]["max"] >= 8000, pending
err = [t for t in spk if t["level"] == "ERROR"][0]
assert not err["still_elevated_after"] and err["per_min"]["during"] > 0
assert not [t for t in spk if t["template"] == "placing order"], "a line that only moves with traffic is not a spike"
# traffic rising 30x with every line in the same proportion: no spikes at all (what the real shop showed)
mk = lambda n, body: [{"ts": 0, "level": "INFO", "body": body, "trace_id": None}] * n
assert lt.spikes(mk(5, "placing order") + mk(5, "Payment charged: transaction 1 in 59 ms"),
                 mk(150, "placing order") + mk(150, "Payment charged: transaction 1 in 900 ms"),
                 mk(40, "placing order") + mk(40, "Payment charged: transaction 1 in 70 ms"), 600, 60, 600) == []
assert lt.spikes([], mk(3, "x"), [], 600, 60, 600) == [], "no baseline, no claim"
# what the real shop showed after an outage: 3 'payment pending' lines in 239, none before -> still there after
after = mk(236, "placing order") + mk(3, "Payment gateway busy after 2689 ms: order 1 accepted with payment pending")
sp = lt.spikes(mk(368, "placing order"), mk(24, "placing order") + mk(12, "Payment gateway busy after 8001 ms: order 1 accepted with payment pending"),
               after, 600, 78, 600)
assert sp and sp[0]["still_elevated_after"] and "payment pending" in sp[0]["template"], sp
assert all("9f1c2a4e" not in json.dumps(t) for t in s["templates"]), "ids must be masked"
print("summary ok:", json.dumps(spk[:2], indent=1)[:600])

# 3. a login that can write is refused, and so is a cluster without security
for cfg, exc in (({**CFG, "user_env": "ADMIN_USER", "password_env": "ADMIN_PASS"}, osrc.NotReadOnly),
                 ({**CFG, "_transport": fake(security=False)}, osrc.Unsecured)):
    try:
        osrc.summary(cfg, INCIDENTS, now=NOW); raise SystemExit(f"should refuse: {exc}")
    except exc as e:
        print("refused ok:", str(e)[:90])

# 4. drill-down by text
dr = osrc.drill(CFG, text="payment pending", start=(NOW - timedelta(hours=1)).isoformat(), end=NOW.isoformat())
assert dr["total_lines"] > 0 and dr["templates"][0]["template"].startswith("Payment gateway busy")

# 5. collect -> store -> leads -> CONTEXT.md (and a refusal is recorded, not raised)
d = Path(tempfile.mkdtemp()); store = Store(d / "c.db")
store.finding("traces", "dependency_incidents", {"oteldemo.PaymentService/Charge": {"healthy_p50_ms": 40, "incidents": [
    {"mode": "down", "start": INC_S.isoformat(), "end": INC_E.isoformat(), "duration_s": 60, "failed": 12, "calls": 12, "fail_after_ms": 2}]}})
answers = {"service": {"name": "checkout", "repo": str(d)}, "logs": {**CFG, "lookback_hours": 24 * 365}}
collect(answers, store, Gate(store, "read-only"))
app = store.latest("logs")["app_logs"]
assert app["around_incidents"] and not app.get("refused"), app
assert any("still over-represented after the incident" in x for x in leads(store)), leads(store)
md = context.write(store, answers, d / "CONTEXT.md").read_text()
assert "## Application logs in production" in md and "still over-represented after the incident ended" in md and "PP_PASS" not in md
assert "pp-pass" not in (d / "c.db").read_bytes().decode(errors="ignore"), "secrets must never be stored"
store2 = Store(d / "c2.db")
collect({**answers, "logs": {**answers["logs"], "_transport": fake(security=False)}}, store2, Gate(store2, "read-only"))
assert "refused" in store2.latest("logs")["app_logs"]

# 6. replica logs: OTLP in, linked to traces, summarised per window
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from prodproxy.tracestore import create_app
db = d / "traces.db"; app_ = create_app(db); c = TestClient(app_)
req = ExportLogsServiceRequest()
rl = req.resource_logs.add(); kv = rl.resource.attributes.add(); kv.key = "service.name"; kv.value.string_value = "checkout-replica"
sl = rl.scope_logs.add()
for i, (sev, body) in enumerate([(9, "Payment gateway busy after 8001 ms: order 1 accepted with payment pending"), (17, "failed to charge card: x")]):
    lr = sl.log_records.add(); lr.time_unix_nano = 1_000 + i; lr.severity_number = sev; lr.body.string_value = body
    lr.trace_id = bytes.fromhex("ab" * 16); lr.span_id = bytes.fromhex("cd" * 8)
assert c.post("/v1/logs", content=req.SerializeToString(), headers={"content-type": "application/x-protobuf"}).status_code == 200
rows = c.get("/api/logs", params={"trace_id": "ab" * 16}).json()
assert [r["level"] for r in rows] == ["INFO", "ERROR"] and rows[0]["span_id"] == "cd" * 8, rows
assert c.get("/api/logs", params={"level": "error"}).json()[0]["body"] == "failed to charge card: x"
rs = replica_log_summary(db, 0)
assert rs["by_level"] == {"ERROR": 1, "INFO": 1}, rs
print("ALL OK")

# 7. incidents a few minutes apart merge into one window; a far one stays separate
ws = osrc.merge_windows([
    {"dependency": "pay", "mode": "slow", "start": "2026-12-17T03:37:10+00:00", "end": "2026-12-17T03:38:03+00:00"},
    {"dependency": "pay", "mode": "slow", "start": "2026-12-17T03:38:37+00:00", "end": "2026-12-17T03:39:03+00:00"},
    {"dependency": "pay", "mode": "down", "start": "2026-12-17T03:44:22+00:00", "end": "2026-12-17T03:45:07+00:00"},
    {"dependency": "pay", "mode": "down", "start": "2026-12-17T04:46:53+00:00", "end": "2026-12-17T04:48:01+00:00"}], timedelta(minutes=10))
# and in a summary: with an outage present, slow blips around it get no windows of their own and don't swallow it
s2 = osrc.summary(CFG, INCIDENTS + [{"dependency": "pay", "mode": "slow", "start": (INC_S - timedelta(minutes=5)).isoformat(),
                                     "end": (INC_S - timedelta(minutes=4)).isoformat()}], now=NOW)
assert len(s2["around_incidents"]) == 1 and "down" in s2["around_incidents"][0]["incident"], s2["around_incidents"]
assert any(t["still_elevated_after"] for t in s2["around_incidents"][0]["spiking_templates"])
assert len(ws) == 2 and ws[0]["mode"] == "down" and ws[0]["end"].startswith("2026-12-17T03:45:07") and len(ws[0]["parts"]) == 3, ws
print("ALL OK (merge)")
