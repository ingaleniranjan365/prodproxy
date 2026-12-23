"""Discovery: draft answers from a repository. Run: uv run python tests/test_discover.py"""
import asyncio, json, os, sys, tempfile
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy.discover import scan, write_draft

# 1. a compose project: an HTTP Python API next to Postgres and Jaeger; a password in .env must never be copied
p = Path(tempfile.mkdtemp()) / "shop"; (p / "api").mkdir(parents=True)
(p / ".env").write_text("DB_HOST=db\nDB_PORT=5432\nDB_URL=postgres://${DB_HOST}:${DB_PORT}/shop\nDB_PASSWORD=hunter2-very-secret\nAPI_PORT=8000\n")
(p / "compose.yaml").write_text("""
services:
  api:
    build: {context: ., dockerfile: api/Dockerfile}
    ports: ["${API_PORT}:8000"]
    environment:
      - DB_URL
      - DB_PASSWORD
      - LOG_LEVEL=info
      - OTEL_SERVICE_NAME=api
    depends_on: [db, jaeger]
  db: {image: postgres:16, environment: {POSTGRES_PASSWORD: "${DB_PASSWORD}"}}
  jaeger: {image: jaegertracing/jaeger:2.5.0, ports: ["16686:16686"]}
""")
(p / "api" / "Dockerfile").write_text("FROM python:3.12\nCOPY . .\nCMD uvicorn app:app --port 8000\n")
(p / "api" / "pyproject.toml").write_text('[project]\nname="api"\ndependencies=["fastapi","opentelemetry-sdk"]\n')
(p / "api" / "app.py").write_text('from fastapi import FastAPI\napp = FastAPI()\n@app.get("/healthz")\ndef h(): return {}\n')
r = write_draft(p)
a = yaml.safe_load(Path(r["answers_file"]).read_text())
assert r["found"]["service"] == "api" and r["found"]["app_services"] == ["api"], r["found"]
assert a["service"]["repo"] == "api" and a["replica"]["health"] == "/healthz", a["replica"]
assert "-e DB_URL=postgres://db:5432/shop" in a["replica"]["start"] and "-e DB_PASSWORD " in a["replica"]["start"] + " "
assert "hunter2" not in Path(r["answers_file"]).read_text(), "secrets must never be copied"
assert a["production_traces"]["base_url"].endswith("_port:jaeger:16686}") and "logs" not in a
assert any("production's application logs" in q for q in r["questions"]) and any("endpoint" in q for q in r["questions"])
assert (p / ".prodproxy" / ".gitignore").exists()
assert Path(write_draft(p)["answers_file"]).name == "answers.draft.yaml", "never overwrite an answers file"
print("compose project ok:", json.dumps(r["questions"], indent=1)[:500])

# 2. no containers at all: a Node service
n = Path(tempfile.mkdtemp()) / "svc"; n.mkdir()
(n / "package.json").write_text('{"name":"svc","scripts":{"start":"node index.js"}}')
(n / "index.js").write_text("app.get('/health', (req, res) => res.send('ok'))\n")
r2 = write_draft(n, "svc")
a2 = yaml.safe_load(Path(r2["answers_file"]).read_text())
assert a2["replica"]["start"] == "PORT={port} npm start" and a2["replica"]["health"] == "/health", a2["replica"]
assert any("start the service locally" in q for q in r2["questions"])

# 3. over MCP, the way VS Code runs it: the server starts in the opened project, with no answers file yet
from prodproxy import mcp_server as m
os.chdir(n.parent / "svc"); (n / ".prodproxy" / "answers.yaml").unlink()
os.environ["PRODPROXY_LOCAL"] = "off"  # without it, a project with no signals goes to local evidence (tests/test_local.py)
async def go():
    try:
        await m.mcp.call_tool("start_task", {"task": "slow"}); raise SystemExit("start_task should ask for discovery first")
    except Exception as e:
        assert "discover_project" in str(e), e
    out = await m.mcp.call_tool("discover_project", {})
    assert "answers.yaml" in str(out)
    out = await m.mcp.call_tool("start_task", {"task": "checkout is slow"})   # finds .prodproxy/answers.yaml on its own
    assert '"service": "svc"' in str(out), out
asyncio.run(go())
print("ALL OK")
