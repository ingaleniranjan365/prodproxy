"""The laddered playbook replaces the full one only when PRODPROXY_LADDER is set."""
import importlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def load(flag: str | None):
    if flag is None:
        os.environ.pop("PRODPROXY_LADDER", None)
    else:
        os.environ["PRODPROXY_LADDER"] = flag
    import prodproxy.mcp_server as m
    return importlib.reload(m)


def main() -> None:
    full = load(None)
    assert full.PLAYBOOK.startswith("You are fixing a production problem with prodproxy, a production-like"), full.PLAYBOOK[:80]
    assert "Rung 1" not in full.PLAYBOOK
    ladder = load("1")
    assert ladder.PLAYBOOK == ladder.LADDER_PLAYBOOK
    for needle in ("Rung 1", "Rung 2", "Rung 3", "collect_production_signals", "start_replica", "timeouts, retries"):
        assert needle in ladder.PLAYBOOK, needle
    assert load("0").PLAYBOOK == full.PLAYBOOK
    load(None)
    print("ALL OK (ladder)")


if __name__ == "__main__":
    main()
