"""No production or staging signals: start_task drafts a local-evidence answers file with no questions, the scenario
reproduces the bug before the fix and passes after it, and the runs are marked as local evidence.

A small Python service with a planted bug, no observability. Uses the real otel-attach (PRODPROXY_OTEL_ATTACH, or the
published archive) and installs OpenTelemetry for Python into a temporary cache when the network allows; without it
the loop still runs, untraced."""
import asyncio
import json
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="prodproxy-local-"))
proj = tmp / "adder"
proj.mkdir()
with socket.socket() as so:
    so.bind(("127.0.0.1", 0))
    port = so.getsockname()[1]
with socket.socket() as so:
    so.bind(("127.0.0.1", 0))
    trace_port = so.getsockname()[1]
(proj / "pyproject.toml").write_text('[project]\nname = "adder"\nversion = "0.1.0"\n')
APP = '''import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse


def add(a, b):
    return a - b  # the bug


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        q = parse_qs(urlparse(self.path).query)
        body = json.dumps({"sum": add(int(q["a"][0]), int(q["b"][0]))}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), H).serve_forever()
'''.replace("PORT", str(port))
(proj / "app.py").write_text(APP)

os.chdir(proj)
os.environ.update({"PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "off", "PRODPROXY_PORT": str(trace_port),
                   "PRODPROXY_CACHE": str(tmp / "cache")})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import mcp_server as m  # noqa: E402

run = lambda coro: json.loads(asyncio.run(coro)) if True else None  # noqa: E731

# 1. no answers file, no signals: start_task drafts one, with no questions
r = run(m.start_task("GET /add?a=2&b=3 returns the wrong sum"))
assert r["mode"] == "local", r
a_text = (proj / ".prodproxy" / "answers.yaml").read_text()
assert "mode: local" in a_text, a_text
rep = r["replica"]
assert rep.get("port") == port and "app.py" in (rep.get("start") or ""), (r, a_text)
print("drafted:", rep)

# 2. collect says there's nothing to collect
assert run(m.collect_production_signals())["mode"] == "local"

# 3. the agent writes the scenario from the issue
(proj / ".prodproxy" / "scenario.yaml").write_text(f'''requests:
  - path: /add?a=2&b=3
    expect_contains: '"sum": 5'
repeat: 5
concurrency: 2
commands:
  - run: python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:{port}/add?a=1&b=1').read(); import app; assert app.add(2, 3) == 5"
''')

r = run(m.start_replica())
assert r["healthy"], r
before = run(m.replay_load(label="before"))["result"]
assert before["evidence"].startswith("local"), before
assert before["ok"] == 0 and before["failure_count"] == 5, before
assert before["commands"][0]["ok"] is False, before["commands"]
print("before:", before["failures"][0], "|", before["commands"][0]["tracing"])

# 4. fix, rebuild, replay
(proj / "app.py").write_text(APP.replace("return a - b  # the bug", "return a + b"))
assert run(m.start_replica())["healthy"]
after = run(m.replay_load(label="after"))["result"]
assert after["ok"] == 5 and after["error_rate"] == 0, after
assert after["commands"][0]["ok"] is True, after["commands"]

cmp = run(m.compare_with_production())
assert cmp["production"]["evidence"].startswith("none"), cmp
assert cmp["replica:after"]["ok"] == 5 and cmp["replica:before"]["ok"] == 0, cmp

# 5. traces, when OpenTelemetry for Python could be installed: the command's HTTP call is a client span
db = proj / ".prodproxy" / "mcp" / "traces.db"
traced = "installed outside" in after["commands"][0]["tracing"]
if traced:
    n = sqlite3.connect(db).execute("select count(*) from spans").fetchone()[0]
    assert n > 0, "OpenTelemetry was attached but no spans arrived"
    print(f"traces: {n} spans")
else:
    print("traces: skipped,", after["commands"][0]["tracing"])
assert not (proj / ".prodproxy" / "otel").exists() and not list(proj.glob("node_modules")), "nothing installed in the project"
asyncio.run(m.stop_replica())
print("ALL OK (local evidence)")
