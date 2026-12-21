"""A replica left running when the MCP server ends is stopped (it runs in its own process group)."""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import mcp_server as m


class FakeReplica:
    def __init__(self):
        self.p = subprocess.Popen(["sleep", "300"], start_new_session=True)

    def stop(self):
        os.killpg(self.p.pid, 15)
        self.p.wait(timeout=5)


class FakeSession:
    replica = None


s = FakeSession()
s.replica = FakeReplica()
pid = s.replica.p.pid
m._sessions["t"] = s
m._shutdown()
time.sleep(0.2)
assert s.replica is None
try:
    os.kill(pid, 0)
    alive = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    assert alive == "" or alive.startswith("Z"), alive
except ProcessLookupError:
    pass
m._shutdown()  # twice is harmless
print("ALL OK (shutdown)")
