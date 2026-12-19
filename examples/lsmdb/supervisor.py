"""Keep a server running the way a container platform does: restart it whenever it exits.

    python3 supervisor.py --log server.log --events events.jsonl --pidfile server.pid [--fresh DIR] -- java -jar app.jar

- Every line the server prints goes to --log with a UTC timestamp in front.
- Every start and exit goes to --events as a JSON line ({"ts", "event", "pid", "how"}).
- The server's pid is kept in --pidfile, so a load script can send it SIGTERM (a rolling deploy) or SIGKILL (an OOM
  kill); the supervisor starts it again a second later.
- --fresh DIR empties DIR once, before the first start (a new replica starts with no data).
- SIGTERM or SIGINT to the supervisor stops the server and the supervisor.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--events", required=True)
    ap.add_argument("--pidfile", required=True)
    ap.add_argument("--fresh", default="")
    ap.add_argument("--restart-delay", type=float, default=1.0)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not cmd:
        sys.exit("no command given")
    if a.fresh:
        shutil.rmtree(a.fresh, ignore_errors=True)
        Path(a.fresh).mkdir(parents=True, exist_ok=True)
    for p in (a.log, a.events, a.pidfile):
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    log = open(a.log, "a", buffering=1)
    events = open(a.events, "a", buffering=1)
    stopping = threading.Event()
    child: list[subprocess.Popen] = []

    def event(kind: str, **kw) -> None:
        events.write(json.dumps({"ts": now(), "event": kind, **kw}) + "\n")

    def stop(signum, _frame) -> None:
        stopping.set()
        for c in child:
            if c.poll() is None:
                c.send_signal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def pump(c: subprocess.Popen) -> None:
        for line in iter(c.stdout.readline, b""):
            log.write(f"{now()} {line.decode(errors='replace').rstrip()}\n")

    while not stopping.is_set():
        c = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        child[:] = [c]
        Path(a.pidfile).write_text(str(c.pid))
        event("start", pid=c.pid)
        t = threading.Thread(target=pump, args=(c,), daemon=True)
        t.start()
        code = c.wait()
        t.join(timeout=2)
        how = (f"signal {signal.Signals(-code).name}" if code < 0 else
               f"exit code {code} (SIGTERM)" if code == 143 else f"exit code {code}")
        event("exit", pid=c.pid, how=how)
        if stopping.is_set():
            break
        time.sleep(a.restart_delay)
    try:
        os.remove(a.pidfile)
    except OSError:
        pass


if __name__ == "__main__":
    main()
