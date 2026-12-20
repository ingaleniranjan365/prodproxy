"""prodproxy's heavy tools wait until the developer chooses prodproxy over a normal fix, unless PRODPROXY_PLAIN_FIRST says otherwise."""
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
    assert m.PLAIN_FIRST == "ask"
    assert m.PLAYBOOK.startswith("Before you start, ask the developer"), m.PLAYBOOK[:80]
    assert "prodproxy is the heavy option" in m.PLAIN_FIRST_MESSAGE
    out = tempfile.mkdtemp()

    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending after a payment outage", False, ANSWERS, out)))
    assert r["plain_first"] == {"status": "ask the developer", "blocking": True, "message": m.PLAIN_FIRST_MESSAGE}, r["plain_first"]
    assert r["next"].startswith("ask the developer"), r["next"]
    for tool in (m.collect_production_signals, m.start_replica):
        assert refused(m, lambda: tool(ANSWERS, out)).startswith("plain_first: ask the developer first"), tool

    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending after a payment outage", True, ANSWERS, out)))
    assert r["plain_first"] == {"status": "developer chose prodproxy"}, r["plain_first"]
    assert r["next"].startswith("collect_production_signals")
    m._require_plain(m._session(ANSWERS, out))

    m._sessions.clear()  # a restarted server keeps the developer's choice for the current task
    m._require_plain(m._session(ANSWERS, out))
    anyio.run(lambda: m.start_task("a new ticket", False, ANSWERS, out))  # a new task asks again
    assert refused(m, lambda: m.start_replica(ANSWERS, out)).startswith("plain_first:")

    assert load("require").PLAIN_FIRST == "ask"  # the old setting name still works

    m = load("advise")
    out = tempfile.mkdtemp()
    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending", False, ANSWERS, out)))
    assert r["plain_first"]["status"] == "ask the developer" and not r["plain_first"]["blocking"]
    m._require_plain(m._session(ANSWERS, out))

    m = load("off")
    assert "Before you start" not in m.PLAYBOOK
    out = tempfile.mkdtemp()
    r = json.loads(anyio.run(lambda: m.start_task("orders stay pending", False, ANSWERS, out)))
    assert r["plain_first"]["status"].startswith("off"), r["plain_first"]
    m._require_plain(m._session(ANSWERS, out))

    load(None)
    print("ALL OK (plain first)")


if __name__ == "__main__":
    main()
