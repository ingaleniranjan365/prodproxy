"""Without production's observability: stated facts, CONTEXT.md marking them, discover's fallback, the otel-attach hook.
Run: uv run python tests/test_stated.py"""
import os
import stat
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import context  # noqa: E402
from prodproxy.approve import Gate  # noqa: E402
from prodproxy.cli import collect  # noqa: E402
from prodproxy.discover import write_draft  # noqa: E402
from prodproxy.replica import Replica, load_bodies  # noqa: E402
from prodproxy.sources.logs import stated_shape  # noqa: E402
from prodproxy.store import Store  # noqa: E402

tmp = Path(tempfile.mkdtemp())

# 1. the developer's description becomes the traffic shape, marked as stated
facts = {"mode": "stated", "rate_rps": 100, "latency_ms": {"p50": 2, "p95": 5},
         "payload_bytes": {"p50": 330, "p99": 3100, "max": 4000}, "error_rate": 0.0,
         "symptoms": "a few frames always come back empty right after an OK", "incidents": ["started after the campaign launch"]}
s = stated_shape(facts)
assert s["stated"] and s["mean_rps"] == 100 and s["payload_size"]["max"] == 4000 and s["events"] is None, s
assert "payload_size" not in stated_shape({"mode": "stated", "rate_rps": 5})  # no sizes stated, none invented

# 2. collect + CONTEXT.md: stated facts are read as such, and app-log notes too
answers = {"service": {"name": "lsmdb", "repo": "."}, "logs": facts,
           "app_logs": {"mode": "stated", "notes": ["no errors in the server log when frames go missing"]},
           "replica": {"cwd": str(tmp), "start": "true", "port": 1}, "approval": {"policy": "read-only"}}
store = Store(tmp / "context.db")
collect(answers, store, Gate(store, "read-only"))
shape = store.latest("logs")["traffic_shape"]
assert shape["stated"] and shape["payload_size"]["p99"] == 3100
md = context.write(store, answers, tmp / "CONTEXT.md").read_text()
assert "stated by the developer, not measured" in md and "Stated, not measured" in md, md
assert "What users see: a few frames always come back empty" in md and "Incident: started after the campaign launch" in md
assert "## Application logs in production (stated by the developer, not read)" in md and "no errors in the server log" in md
assert "peak" not in md.split("## Production traffic shape")[1].split("##")[0]  # nothing measured is claimed
# the replica's synthetic bodies follow the stated sizes
corpus = tmp / "corpus.yaml"
corpus.write_text(yaml.safe_dump([{"text": "word " * 2000}]))
bodies = load_bodies({"corpus": str(corpus), "corpus_field": "text", "field": "body"},
                     {"payload_size": {"p10": 100, "p50": 330, "p90": 3100}}, 50)
assert all(100 <= len(b["body"]) <= 3100 for b in bodies)

# 3. discover: no observability in the repository -> a stated-facts template and the question
p = tmp / "plainsvc"
p.mkdir()
(p / "package.json").write_text('{"name":"svc","scripts":{"start":"node server.js"}}')
(p / "server.js").write_text("require('http').createServer((q,r)=>r.end('ok')).listen(8080)\n")
r = write_draft(p)
a = yaml.safe_load(Path(r["answers_file"]).read_text())
assert a["logs"]["mode"] == "stated" and "TODO" in str(a["logs"]["rate_rps"]), a.get("logs")
assert any("describe production in logs (mode: stated)" in q and "otel-attach" in q for q in r["questions"]), r["questions"]

# 4. the otel-attach hook: a stand-in otel-attach writes the wrapper; the replica starts through it
fake = tmp / "fake-otel-attach"
fake.write_text('#!/usr/bin/env bash\nmkdir -p .observability && printf "#!/usr/bin/env bash\\nexec \\"\\$@\\"\\n" > .observability/run-with-otel.sh\n'
                'echo OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 > .observability/otel.env\n')
fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
os.environ["PRODPROXY_OTEL_ATTACH"] = str(fake)
svc = tmp / "svc"
svc.mkdir()
rep = Replica({"cwd": str(svc), "start": "java -jar app.jar", "port": 9, "tracing": {"agent": "otel-attach", "language": "java"}}, store, tmp)
env: dict = {}
cmd = rep._traced("java -jar app.jar", env)
assert cmd == f"bash {svc / '.observability' / 'run-with-otel.sh'} java -jar app.jar", cmd
assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:4318"
# otel-attach failing leaves the replica running without traces, and says so
os.environ["PRODPROXY_OTEL_ATTACH"] = "false"
svc2 = tmp / "svc2"
svc2.mkdir()
rep2 = Replica({"cwd": str(svc2), "start": "java -jar app.jar", "port": 9, "tracing": {"agent": "otel-attach", "language": "java"}}, store, tmp)
assert rep2._traced("java -jar app.jar", {}) == "java -jar app.jar"
assert any(o == "otel-attach" for _, _, o, _ in store.rows("select ts, attempt, outcome, detail from runs"))
print("ALL OK (stated)")
