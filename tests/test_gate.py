"""The two-level gate (assess_fit), the project's own tests before and after a fix (run_project_tests), and both
showing up in start_task, compare_with_production and CONTEXT.md."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from prodproxy import gate, projtests  # noqa: E402

# level 1: a bug the code and a unit test show is skipped; anything that crosses components and depends on runtime,
# or where the agent is unsure, goes through the loop (accuracy first); level 2: signals decide the mode only
assert gate.decide({"cause_visible_in_code": True, "unit_test_shows_it": True}, True)["verdict"] == "skip"
d = gate.decide({"cause_visible_in_code": True, "unit_test_shows_it": True, "crosses_components": True,
                 "depends_on_runtime": True}, False)
assert d["verdict"] == "use" and d["mode"] == "local", d
assert gate.decide({"unit_test_shows_it": True}, True) == {**gate.decide({"unit_test_shows_it": True}, True)}
assert gate.decide({"unit_test_shows_it": True}, True)["verdict"] == "use"   # unsure where the cause is
assert gate.decide({"cause_visible_in_code": False, "unit_test_shows_it": True}, True)["mode"] == "production"

# failing-test names from common runners
assert projtests.failing("FAILED tests/test_a.py::test_x - assert 1 == 2\n") == ["tests/test_a.py::test_x"]
assert projtests.failing("--- FAIL: TestFoo (0.00s)\n") == ["TestFoo"]
assert projtests.failing("FAIL: test_mul (tests.test_calc.T.test_mul)\n") == ["test_mul (tests.test_calc.T.test_mul)"]
assert projtests.failing("test parse::empty ... FAILED\n") == ["parse::empty"]
assert projtests.failing("FooTest > testBar FAILED\n") == ["FooTest > testBar"]

# the MCP tools, on a small Python project with a unit test suite
tmp = Path(tempfile.mkdtemp(prefix="prodproxy-gate-"))
proj = tmp / "calc"
(proj / "tests").mkdir(parents=True)
(proj / "tests/__init__.py").write_text("")
(proj / "pyproject.toml").write_text('[project]\nname = "calc"\nversion = "0.1.0"\n')
(proj / "calc.py").write_text("def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n")
(proj / "tests/test_calc.py").write_text(
    "import unittest\nfrom calc import add, mul\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n"
    "    def test_mul(self):\n        self.assertEqual(mul(2, 3), 6)\n")
assert projtests.detect(proj) == [{"run": "python -m pytest -q -rf", "kind": "unit"}], projtests.detect(proj)
(proj / ".prodproxy").mkdir()
(proj / ".prodproxy/answers.yaml").write_text(
    "mode: local\nservice: {name: calc, repo: " + str(proj) + "}\nreplica: {kind: none}\n"
    "tests: [{run: " + json.dumps(f"{sys.executable} -m unittest discover -s tests -t .") + ", kind: unit}]\n")
os.chdir(proj)
os.environ.update({"PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "off", "PRODPROXY_PROJECT_DIR": str(proj)})
from prodproxy import mcp_server as m  # noqa: E402

assert m.PLAYBOOK.startswith(m.GATE_NOTE)
run = lambda coro: json.loads(asyncio.run(coro))  # noqa: E731
r = run(m.assess_fit(cause_visible_in_code=True, unit_test_shows_it=True, crosses_components=False,
                     depends_on_runtime=False, flow="A user adds two numbers and sees the sum."))
assert r["verdict"] == "skip", r
# escalation: start_task after a skip records it, and carries the flow
r = run(m.start_task("add is wrong for negative numbers", go_ahead=True))
assert r["fit"]["verdict"] == "skip" and "adds two numbers" in r["flow"], r
before = run(m.run_project_tests(label="before"))
assert all(x["ok"] for x in before["runs"]), before
(proj / "calc.py").write_text("def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a + b  # broke it\n")
after = run(m.run_project_tests(label="after"))
reg = after["compared_with_before"]
assert reg["regressed"] and any("test_mul" in n for n in reg["new_failures"]), after
cmp = run(m.compare_with_production())
assert cmp["project_tests"]["regressed"] and "regressed" in cmp["note"], cmp
ctx = asyncio.run(m.read_context())
for part in ("## Fit decision", "## User-facing flow", "## Project tests", "Escalated", "test_mul"):
    assert part in ctx, part

# the gate note can be turned off (the forced-prodproxy experiments)
code = "import prodproxy.mcp_server as m; print('GATE' if m.PLAYBOOK.startswith(m.GATE_NOTE) else 'NONE')"
env = {**os.environ, "PYTHONPATH": str(ROOT), "PRODPROXY_GATE": "off"}
assert subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip() == "NONE"
print("ALL OK (gate, project tests)")
