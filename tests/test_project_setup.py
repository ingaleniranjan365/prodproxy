"""The MCP server starts in PRODPROXY_PROJECT_DIR and reads that project's .prodproxy/.env, never overriding."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import mcp_server as m

d = tempfile.mkdtemp()
(Path(d) / ".prodproxy").mkdir()
(Path(d) / ".prodproxy" / ".env").write_text('# comment\nPRODPROXY_TEST_PW="s3cret"\nPRODPROXY_TEST_KEEP=1\n')
os.environ["PRODPROXY_PROJECT_DIR"] = d
os.environ["PRODPROXY_TEST_KEEP"] = "already set"
m._project_setup()
assert os.getcwd() == os.path.realpath(d), os.getcwd()
assert os.environ["PRODPROXY_TEST_PW"] == "s3cret"
assert os.environ["PRODPROXY_TEST_KEEP"] == "already set"
print("ALL OK (project setup)")
