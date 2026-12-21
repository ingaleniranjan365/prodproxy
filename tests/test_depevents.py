"""A dependency's own event log (a managed Redis's failover and endpoint change) is read and shown to the agent."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy.cli import collect  # noqa: E402
from prodproxy.context import write  # noqa: E402
from prodproxy.approve import Gate  # noqa: E402
from prodproxy.store import Store  # noqa: E402


def main() -> None:
    d = Path(tempfile.mkdtemp())
    ev = d / "redis-events.jsonl"
    ev.write_text("\n".join(json.dumps(e) for e in [
        {"ts": "2026-12-21T09:05:00.000Z", "source": "managed-redis", "message": "Failover to replica node node-002 started"},
        {"ts": "2026-12-21T09:06:30.000Z", "source": "managed-redis", "message": "Primary endpoint now resolves to node-002",
         "endpoint_node": "node-002"},
        "not json"]).replace('"not json"', "not json") + "\n")
    answers = {"service": {"name": "cart-api", "repo": str(d)}, "approval": {"policy": "read-only"},
               "dependency_events": [{"dependency": "managed Redis", "mode": "file", "path": str(ev)}]}
    store = Store(d / "s.db")
    collect(answers, store, Gate(store, "read-only"))
    found = store.latest("logs")["dependency_events"]
    assert found[0]["total"] == 2 and found[0]["events"][1]["endpoint_node"] == "node-002", found
    write(store, answers, d / "CONTEXT.md"); md = (d / "CONTEXT.md").read_text()
    assert "## Dependency events in production" in md and "Primary endpoint now resolves to node-002" in md, md
    print("ALL OK (dependency events)")


if __name__ == "__main__":
    main()
