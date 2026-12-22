#!/usr/bin/env python3
"""The orchestrator's part in production: runs the service, probes GET /health every --every seconds (timeout 1 s), and
after --failures failed probes in a row kills the container and starts it again, as a Kubernetes liveness probe would.
Each probe failure and restart goes to the orchestrator's event log (--events). The service's output is appended to
--log across restarts.

  supervisor.py --port PORT --events FILE --log FILE [--every 2] [--failures 3] -- node server.js
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request


def now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def main() -> None:
    argv = sys.argv[1:]
    cmd = argv[argv.index("--") + 1:] if "--" in argv else ["node", "server.js"]
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--events", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--every", type=float, default=2)
    ap.add_argument("--failures", type=int, default=3)
    a = ap.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    events = open(a.events, "a", buffering=1)

    def event(msg: str, **kw) -> None:
        events.write(json.dumps({"ts": now(), "source": "orchestrator", "message": msg, **kw}) + "\n")

    def start() -> subprocess.Popen:
        return subprocess.Popen(cmd, stdout=open(a.log, "a"), stderr=subprocess.STDOUT, env=os.environ.copy())

    proc, failed, restarts = start(), 0, 0
    signal.signal(signal.SIGTERM, lambda *_: (proc.kill(), sys.exit(0)))
    time.sleep(3)
    while True:
        time.sleep(a.every)
        if proc.poll() is not None:
            event("Container exited; starting it again", exit_code=proc.returncode)
            proc, failed = start(), 0
            restarts += 1
            time.sleep(3)
            continue
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{a.port}/health", timeout=1).read()
            failed = 0
        except Exception as e:
            failed += 1
            event(f"Liveness probe failed: GET /health {type(e).__name__}", consecutive_failures=failed)
            if failed >= a.failures:
                proc.kill()
                proc.wait()
                restarts += 1
                event(f"Liveness probe failed {failed} times; killed the container and started it again", restarts=restarts)
                proc, failed = start(), 0
                time.sleep(3)


if __name__ == "__main__":
    main()
