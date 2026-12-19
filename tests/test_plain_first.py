"""prodproxy's deeper tools wait for evidence that a fix without prodproxy failed, unless PRODPROXY_PLAIN_FIRST says otherwise."""
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

import anyio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ANSWERS = str(ROOT / "examples/otel-demo/checkout.answers.yaml")
EVIDENCE = ("Raised the retry backoff in checkout's charge call; go test passes, but the load script still "
            "leaves 14% of orders pending after the payment outage ends.")


def load(flag: str | None):
    if flag is None:
        os.environ.pop("PRODPROXY_PLAIN_FIRST", None)
    else:
        os.environ["PRODPROXY_PLAIN_FIRST"] = flag
    import prodproxy.mcp_server as m
    return importlib.reload(m)


def refused(m, call) -> str:
    try:
        anyio.run(call)
    except m.ToolError as e:
        return str(e)
    return ""


def main() -> None:
    m = load(None)
    assert m.PLAIN_FIRST == "require"
    assert m.PLAYBOOK.startswith("Before you start: Try this without prodproxy first.")
    out = tempfile.mkdtemp()

    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending after a payment outage", "", ANSWERS, out)))
    assert r["plain_first"]["status"] == "missing" and r["plain_first"]["required"], r["plain_first"]
    assert r["next"].startswith("fix it without prodproxy"), r["next"]
    for tool in (m.collect_production_signals, m.start_replica):
        assert refused(m, lambda: tool(ANSWERS, out)).startswith("plain_first: Try this without prodproxy first."), tool
    assert "too short" in refused(m, lambda: m.start_task("orders stay pending", "tests pass", ANSWERS, out))

    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending after a payment outage", EVIDENCE, ANSWERS, out)))
    assert r["plain_first"] == {"status": "evidence recorded", "plain_attempt": EVIDENCE}, r["plain_first"]
    assert r["next"].startswith("collect_production_signals")
    m._require_plain(m._session(ANSWERS, out))
    assert "## Fix tried without prodproxy" in (Path(out) / "CONTEXT.md").read_text()

    m._sessions.clear()  # a restarted server keeps the evidence of the current task
    m._require_plain(m._session(ANSWERS, out))
    anyio.run(lambda: m.start_task("a new ticket", "", ANSWERS, out))  # a new task needs its own evidence
    assert refused(m, lambda: m.start_replica(ANSWERS, out)).startswith("plain_first:")

    m = load("advise")
    out = tempfile.mkdtemp()
    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending", "", ANSWERS, out)))
    assert r["plain_first"]["status"] == "missing" and not r["plain_first"]["required"]
    m._require_plain(m._session(ANSWERS, out))

    m = load("off")
    assert "Before you start" not in m.PLAYBOOK
    out = tempfile.mkdtemp()
    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending", "", ANSWERS, out)))
    assert r["plain_first"]["status"].startswith("not checked"), r["plain_first"]
    m._require_plain(m._session(ANSWERS, out))

    load(None)
    print("ALL OK (plain first)")


if __name__ == "__main__":
    main()
