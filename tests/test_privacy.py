"""The security wing: the privacy layer, the developer's review, staging reads, sandbox settings.
Run: uv run python tests/test_privacy.py"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import context, privacy, review, secure, staging  # noqa: E402
from prodproxy.approve import Gate  # noqa: E402
from prodproxy.cli import collect  # noqa: E402
from prodproxy.privacy import Privacy, field_class  # noqa: E402
from prodproxy.store import Store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
REAL = ["ann.smith@acme.com", "bob@corp.io", "81.2.69.160", "4242424242424242", "987654321", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXRoaXM",
        "8f14e45f-ceea-467a-9575-6b8b1a0c3c11", "s3cr3t-pa55"]

# 1. classes by name, stand-ins by shape, the same stand-in for the same value, secrets gone
assert field_class("user_id") == field_class("enduser.id") == field_class("customer") == "identifier"
assert field_class("Authorization") == field_class("api_key") == field_class("password") == "secret"
assert field_class("client.address") == "network" and field_class("email") == "contact" and field_class("first_name") == "person"
assert field_class("latency_ms") == field_class("trace_id") == field_class("http.route") == field_class("heap_used_bytes") == "safe"
p = Privacy({}, key=b"k" * 32)
ev = {"ts": "2026-12-21T10:00:00+00:00", "path": "/users/987654321/orders/8f14e45f-ceea-467a-9575-6b8b1a0c3c11?email=ann.smith@acme.com&page=2",
      "status": 500, "latency_ms": 12, "user_id": 987654321, "email": "ann.smith@acme.com", "client_ip": "81.2.69.160",
      "message": "card 4242424242424242 declined for bob@corp.io from 81.2.69.160", "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXRoaXM",
      "password": "s3cr3t-pa55", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "heap_used_bytes": 1048576}
o = p.walk(ev, "test")
dump = json.dumps(o)
assert not any(r in dump for r in REAL), dump
assert o["status"] == 500 and o["latency_ms"] == 12 and o["trace_id"] == ev["trace_id"] and o["heap_used_bytes"] == 1048576
assert isinstance(o["user_id"], int) and len(str(o["user_id"])) == 9 and o["email"].endswith("@example.test")
assert o["email"] in o["path"] and str(o["user_id"]) in o["path"] and "page=2" in o["path"]  # consistent everywhere
assert o["client_ip"] in o["message"] and o["password"] == "<secret>" and o["authorization"] == "<secret>"
assert p.walk(ev, "again") == o                                                    # deterministic
assert Privacy({}, key=b"x" * 32).walk(ev, "t")["email"] != o["email"]             # keyed: another project, other stand-ins
assert Privacy({"mode": "mask"}, key=b"k" * 32).walk(ev, "t")["email"] == "<contact>"
assert Privacy({"mode": "off"}, key=b"k" * 32).walk(ev, "t") == ev
assert Privacy({"drop": ["message"]}, key=b"k" * 32).walk(ev, "t").get("message") is None
assert Privacy({"sensitive": ["sku_owner"]}, key=b"k" * 32).walk({"sku_owner": "acme-77"}, "t")["sku_owner"] != "acme-77"
rep = p.report()
assert rep["replaced"]["secret"] >= 2 and not any(r in json.dumps(rep) for r in REAL), rep

# 2. collect: production files in, nothing real out (store, CONTEXT.md); the key is created and kept out of git's way
reqs = tmp / "requests.jsonl"
reqs.write_text("\n".join(json.dumps({**ev, "ts": f"2026-12-21T10:00:{i:02d}+00:00"}) for i in range(30)) + "\n")
dep = tmp / "events.jsonl"
dep.write_text(json.dumps({"ts": "2026-12-21T10:00:05Z", "message": "failover requested by ann.smith@acme.com"}) + "\n")
answers = {"service": {"name": "svc", "repo": str(tmp)}, "logs": {"mode": "file", "path": str(reqs)},
           "dependency_events": [{"dependency": "db", "path": str(dep)}],
           "replica": {"cwd": str(tmp), "start": "true", "port": 1}, "load": {"script": "true", "env": {"REQUEST_LOG": str(reqs)}}}
out = tmp / ".prodproxy" / "mcp"
store = Store(out / "context.db")
priv = privacy.for_project(answers, out)
assert privacy.key_path(out) == tmp / ".prodproxy" / "privacy.key" and (tmp / ".prodproxy" / "privacy.key").exists()
assert oct((tmp / ".prodproxy" / "privacy.key").stat().st_mode)[-3:] == "600"
collect(answers, store, Gate(store, "read-only"), priv)
md = context.write(store, answers, out / "CONTEXT.md").read_text()
db_text = "\n".join(v for (v,) in store.rows("select value from findings"))
assert not any(r in db_text or r in md for r in REAL), [r for r in REAL if r in db_text or r in md]
assert "## Privacy" in md and "synthetic stand-ins" in md
assert store.latest("logs")["traffic_shape"]["events"] == 30

# 3. the replay gets a synthesized copy of production's request log, never the original
load = privacy.sanitize_load(answers["load"], answers, priv, out)
copy = Path(load["env"]["REQUEST_LOG"])
assert copy != reqs and copy.exists() and not any(r in copy.read_text() for r in REAL)
assert json.loads(copy.read_text().splitlines()[0])["latency_ms"] == 12

# 4. a synthetic source (otel-attach's own load, staging with fake data) passes untouched and needs no review
syn = {**answers, "logs": {**answers["logs"], "synthetic": True}, "dependency_events": [], "privacy": {"review": True}}
s2 = Store(tmp / "syn" / "context.db")
collect(syn, s2, Gate(s2, "read-only"), privacy.for_project(syn, tmp / "syn"))
assert "ann.smith@acme.com" in json.dumps(s2.latest("logs")["traffic_shape"])
assert not review.needs_review(privacy.for_project(syn, tmp / "syn"), syn)
assert privacy.sanitize_load(syn["load"], syn, privacy.for_project(syn, tmp / "syn"), tmp / "syn")["env"]["REQUEST_LOG"] == str(reqs)

# 5. review: what the agent would see, the developer's choice per source, and a decision only the developer can sign
ra = {**answers, "privacy": {"review": True}}
rpriv = privacy.for_project(ra, out)
assert review.needs_review(rpriv, ra)
pending = review.fresh_pending(out)
collect(ra, pending, Gate(pending, "read-only"), rpriv)
d = review.disclosure(pending, ra)
assert set(d["groups"]) == {"request_logs", "dependency_events"} and d["groups"]["request_logs"]["replaced"]
text = review.render(d)
assert "example.test" in text and not any(r in text for r in REAL)
pp = out / "pending" / "context.db"
assert review.read_decision(out, rpriv.key, pp) is None
review.write_decision(out, b"not the key" * 3, pp, {"request_logs": True, "dependency_events": True})  # forged
assert review.read_decision(out, rpriv.key, pp) is None
review.write_decision(out, rpriv.key, pp, {"request_logs": True, "dependency_events": False})
dec = review.read_decision(out, rpriv.key, pp)
assert dec == {"request_logs": True, "dependency_events": False}
final = Store(tmp / "final" / "context.db")
assert review.commit(Store(pp), final, dec, "test") == ["request_logs"]
assert final.latest("logs").get("traffic_shape") and not final.latest("logs").get("dependency_events")
assert any(r[3] == "denied" for r in final.rows("select kind, action, target, decision from approvals where kind='privacy-review'"))

# 6. the MCP tool: with review and no form support, it waits; after a signed decision, it hands over only what was approved
os.environ["PRODPROXY_PLAIN_FIRST"] = "off"
import prodproxy.mcp_server as ms  # noqa: E402
ms.PLAIN_FIRST = "off"
apath = tmp / "answers.yaml"
apath.write_text(yaml.safe_dump(ra))
mout = tmp / "m" / ".prodproxy" / "mcp"
r1 = json.loads(asyncio.run(ms.collect_production_signals(str(apath), str(mout))))
assert r1["status"] == "waiting for the developer's review" and "prodproxy review" in r1["what_to_tell_the_developer"]
assert (mout / "REVIEW.md").exists() and not ms._session(str(apath), str(mout)).store.latest("logs").get("traffic_shape")
mpriv = privacy.for_project(ra, mout)
review.write_decision(mout, mpriv.key, mout / "pending" / "context.db", {"request_logs": True, "dependency_events": False})
r2 = json.loads(asyncio.run(ms.collect_production_signals(str(apath), str(mout))))
assert r2["developer_review"] == {"approved": ["request_logs"], "dropped": ["dependency_events"]}, r2
assert r2["traffic_shape"]["events"] == 30 and r2["dependency_events"] is None and not any(r in json.dumps(r2) for r in REAL)

# 7. staging: one SELECT, read-only, capped, allowlisted tables, through the privacy layer
sdb = tmp / "staging.db"
con = sqlite3.connect(sdb)
con.execute("create table orders (id integer, customer_email text, amount_cents integer, currency text)")
con.executemany("insert into orders values (?,?,?,?)", [(i, f"c{i}@shop.com", 100 * i, "EUR" if i % 3 else None) for i in range(1, 400)])
con.execute("create table secrets (k text)")
con.commit()
con.close()
sa = {"staging": {"databases": [{"name": "orders-staging", "engine": "sqlite", "path": str(sdb), "tables": ["orders"], "row_limit": 25}]}}
res = staging.read(sa, "orders-staging", sql="select * from orders where currency is null")
assert res["returned"] == 25 and all(r["currency"] is None for r in res["rows"])
rows = Privacy({}, key=b"k" * 32).walk(res["rows"], "staging")
assert all(r["customer_email"].endswith("@example.test") and isinstance(r["amount_cents"], int) for r in rows)
for bad in ("delete from orders", "select 1; drop table orders", "select * from secrets", "with x as (select 1) insert into orders values (1)",
            "select * into copy from orders"):
    try:
        staging.read(sa, "orders-staging", sql=bad)
        raise AssertionError(f"allowed: {bad}")
    except ValueError:
        pass
assert staging.check_sql("select 'drop table orders' as s from orders")  # words inside a string literal are fine
os.chmod(sdb, 0o644)

# 8. sandbox settings: raw production files, the key, pending data and the decision file are off limits; network untouched
st = secure.rules(answers, tmp, tmp / ".prodproxy")
deny = " ".join(st["permissions"]["deny"])
assert f"Read(/{reqs.resolve()})" in st["permissions"]["deny"] and "privacy.key" in deny and "review-decision.json" in deny
assert st["sandbox"]["enabled"] and st["sandbox"]["allowUnsandboxedCommands"] is False and "network" not in st["sandbox"]
path, merged = secure.write({**answers, "logs": {**answers["logs"], "token_env": "PROD_LOGS_TOKEN"}}, tmp, tmp / ".prodproxy")
assert {"name": "PROD_LOGS_TOKEN", "mode": "deny"} in merged["sandbox"]["credentials"]["envVars"]
path.write_text(json.dumps({**merged, "permissions": {**merged["permissions"], "allow": ["Bash(npm test)"]}}))
_, again = secure.write(answers, tmp, tmp / ".prodproxy")
assert again["permissions"]["allow"] == ["Bash(npm test)"]  # the project's own settings are kept

print("ok: privacy layer, review, staging and sandbox settings")
