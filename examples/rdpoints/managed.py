#!/usr/bin/env python3
"""A managed-Redis stand-in for the points API: one Redis node that the provider restarts for maintenance.

The node is a redis-server on --port (AOF on, fsync on every write, so a restart loses nothing). A maintenance stops
it gracefully, keeps it down for DOWN seconds (connections are refused meanwhile), and starts it again from its AOF,
the way a provider's patch restart looks to a client. The provider's event log goes to --events (JSON lines).

  managed.py --port 6379 --control 6390 --dir DIR [--events FILE] [--maintenance-after S --down S [--every S]]

Control port: send "maintenance DOWN" and a newline; it answers "ok" once the node is stopped.
"""
import argparse
import json
import os
import signal
import socket
import subprocess
import threading
import time

NODE = "points-redis-001"


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


class Node:
    def __init__(self, a):
        self.a, self.proc, self.lock = a, None, threading.Lock()
        os.makedirs(a.dir, exist_ok=True)
        self.ev = open(a.events, "a", buffering=1) if a.events else None

    def event(self, msg: str) -> None:
        if self.ev:
            self.ev.write(json.dumps({"ts": stamp(time.time()), "source": "managed-redis", "node": NODE, "message": msg}) + "\n")

    def start(self) -> None:
        self.proc = subprocess.Popen(["redis-server", "--port", str(self.a.port), "--bind", "127.0.0.1", "--dir", self.a.dir,
                                      "--appendonly", "yes", "--appendfsync", "always", "--save", ""],
                                     stdout=open(os.path.join(self.a.dir, "redis.log"), "a"), stderr=subprocess.STDOUT)
        end = time.time() + 20
        while time.time() < end:
            try:
                socket.create_connection(("127.0.0.1", self.a.port), 0.5).close()
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("redis-server did not start")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)  # graceful: Redis flushes its AOF and exits
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def maintenance(self, down: float, done: threading.Event | None = None) -> None:
        with self.lock:
            self.event(f"Maintenance started on node {NODE}: applying an engine security patch; the node restarts")
            time.sleep(0.5)
            self.event(f"Node {NODE} is restarting; connections are refused until it is available again")
            self.stop()
            if done:
                done.set()
            time.sleep(down)
            self.start()
            self.event(f"Node {NODE} is available again (down {down:g} s)")
            self.event(f"Maintenance completed on node {NODE}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--events", default="")
    ap.add_argument("--maintenance-after", type=float, default=0)
    ap.add_argument("--down", type=float, default=15)
    ap.add_argument("--every", type=float, default=0)
    a = ap.parse_args()
    node = Node(a)
    node.start()
    node.event(f"Node {NODE} is available")

    def schedule():
        time.sleep(a.maintenance_after)
        while True:
            node.maintenance(a.down)
            if not a.every:
                return
            time.sleep(a.every)

    if a.maintenance_after:
        threading.Thread(target=schedule, daemon=True).start()

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.control))
    srv.listen(8)

    def handle(c: socket.socket) -> None:
        with c:
            parts = c.recv(200).decode().split()
            if parts[:1] == ["maintenance"]:
                done = threading.Event()
                threading.Thread(target=node.maintenance, args=(float(parts[1]) if len(parts) > 1 else a.down, done), daemon=True).start()
                done.wait(20)
                c.sendall(b"ok\n")
            else:
                c.sendall(b"unknown command\n")

    def bye(*_):
        node.stop()
        os._exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=handle, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()
