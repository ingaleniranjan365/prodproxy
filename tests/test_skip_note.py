"""The MCP server tells the agent to skip prodproxy before any tool call when a repository has no signals."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = "import prodproxy.mcp_server as m; print('SKIP' if m.PLAYBOOK.startswith(m.SKIP_NOTE) else 'USE')"


def playbook(project: Path, **env) -> str:
    e = {**os.environ, "PRODPROXY_PROJECT_DIR": str(project), "PYTHONPATH": str(ROOT), **env}
    return subprocess.run([sys.executable, "-c", CODE], env=e, capture_output=True, text=True, cwd=project).stdout.strip()


with tempfile.TemporaryDirectory() as d:
    p = Path(d)
    (p / "app.py").write_text("print('hi')\n")
    assert playbook(p) == "SKIP", playbook(p)
    assert playbook(p, PRODPROXY_SKIP_ADVICE="off") == "USE"
    (p / ".prodproxy").mkdir()
    (p / ".prodproxy/answers.yaml").write_text("service: {name: shop}\nobservability: {traces: {kind: jaeger, url: http://jaeger:16686}}\n")
    assert playbook(p) == "USE", playbook(p)
    (p / ".prodproxy/answers.yaml").write_text("mode: local\n")
    assert playbook(p) == "SKIP"
print("ALL OK (skip note)")
