#!/usr/bin/env python3
"""A stand-in for a managed Redis (ElastiCache-style, cluster mode off): two nodes, one primary and one replica, behind
a primary endpoint. Like a DNS name, the endpoint sends each new connection to the node it currently names; a
connection that is already open stays on the node it reached.

  managed.py --endpoint PORT --nodes PORT_A,PORT_B --control PORT [--dir DIR] [--events FILE]
             [--upgrade-after S] [--endpoint-lag S] [--restart-after S]

The control port takes one line per connection:
  failover LAG RESTART   start a failover now: promote the replica, make the old primary its replica, point the
                         endpoint at the new primary LAG seconds later, and restart the old primary (engine upgrade)
                         RESTART seconds after that
  status                 the nodes' roles and the endpoint's current node, as JSON
With --upgrade-after S it runs one such maintenance by itself, S seconds after starting. Every step is written to
--events as JSON lines, as the provider's event log would show them.
"""
import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path


def now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def resp(port: int, *args: str, timeout: float = 3) -> str:
    """Send one command to a node; return its reply as text (errors start with '-'; bulk replies are returned whole)."""
    with socket.create_connection(("127.0.0.1", port), timeout) as s:
        s.sendall(f"*{len(args)}\r\n".encode() + b"".join(f"${len(a.encode())}\r\n{a}\r\n".encode() for a in args))
        data = b""
        while b"\r\n" not in data:
            chunk = s.recv(65536)
            if not chunk:
                return data.decode(errors="replace").strip()
            data += chunk
        if data[:1] == b"$" and not data.startswith(b"$-1"):
            head, _, body = data.partition(b"\r\n")
            need = int(head[1:]) + 2
            while len(body) < need:
                chunk = s.recv(65536)
                if not chunk:
                    break
                body += chunk
            return body[:need - 2].decode(errors="replace")
        return data.decode(errors="replace").strip()


class Managed:
    def __init__(self, a):
        self.a = a
        self.ports = [int(p) for p in a.nodes.split(",")]
        self.names = {self.ports[0]: "node-001", self.ports[1]: "node-002"}
        self.target = self.ports[0]
        self.procs: dict[int, subprocess.Popen] = {}
        self.dir = Path(a.dir or f"/tmp/managed-redis-{a.endpoint}")
        self.events = open(a.events, "a", buffering=1) if a.events else None
        self.busy = False

    def event(self, msg: str, **kw) -> None:
        line = {"ts": now(), "source": "managed-redis", "message": msg, **kw}
        print(json.dumps(line), flush=True)
        if self.events:
            self.events.write(json.dumps(line) + "\n")

    def start_node(self, port: int, replica_of: int | None) -> None:
        d = self.dir / str(port)
        d.mkdir(parents=True, exist_ok=True)
        cmd = [shutil.which("redis-server") or "redis-server", "--port", str(port), "--bind", "127.0.0.1",
               "--save", "", "--appendonly", "no", "--dir", str(d), "--protected-mode", "no"]
        if replica_of:
            cmd += ["--replicaof", "127.0.0.1", str(replica_of)]
        self.procs[port] = subprocess.Popen(cmd, stdout=open(d / "redis.log", "a"), stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                if resp(port, "PING", timeout=0.5) == "+PONG":
                    return
            except OSError:
                time.sleep(0.1)
        sys.exit(f"redis-server on {port} did not start; see {d}/redis.log")

    def stop_node(self, port: int) -> None:
        p = self.procs.pop(port, None)
        if p:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()

    def role(self, port: int) -> str:
        try:
            r = resp(port, "INFO", "replication", timeout=0.5)
            return "primary" if "role:master" in r else "replica" if "role:slave" in r else "?"
        except OSError:
            return "down"

    async def pipe(self, r: asyncio.StreamReader, w: asyncio.StreamWriter, other: asyncio.StreamWriter) -> None:
        try:
            while data := await r.read(65536):
                other.write(data)
                await other.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            for x in (w, other):
                try:
                    x.close()
                except Exception:
                    pass

    async def client(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        try:
            ur, uw = await asyncio.open_connection("127.0.0.1", self.target)
        except OSError:
            cw.close()
            return
        await asyncio.gather(self.pipe(cr, cw, uw), self.pipe(ur, uw, cw))

    async def failover(self, lag: float, restart: float) -> None:
        if self.busy:
            return
        self.busy = True
        old, new = self.target, next(p for p in self.ports if p != self.target)
        self.event(f"Failover to replica node {self.names[new]} started", node=self.names[new])
        await asyncio.to_thread(resp, new, "REPLICAOF", "NO", "ONE")
        await asyncio.to_thread(resp, old, "REPLICAOF", "127.0.0.1", str(new))
        self.event(f"Failover to replica node {self.names[new]} completed; {self.names[old]} is now a replica",
                   primary=self.names[new], replica=self.names[old])
        await asyncio.sleep(lag)
        self.target = new
        self.event(f"Primary endpoint now resolves to {self.names[new]}", endpoint_node=self.names[new])
        await asyncio.sleep(restart)
        self.event(f"Restarting node {self.names[old]} for engine upgrade", node=self.names[old])
        await asyncio.to_thread(self.stop_node, old)
        await asyncio.to_thread(self.start_node, old, new)
        self.event(f"Node {self.names[old]} restarted as a replica of {self.names[new]}", node=self.names[old])
        self.busy = False

    async def control(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        line = (await r.readline()).decode().split()
        if line and line[0] == "failover":
            lag = float(line[1]) if len(line) > 1 else self.a.endpoint_lag
            restart = float(line[2]) if len(line) > 2 else self.a.restart_after
            asyncio.create_task(self.failover(lag, restart))
            w.write(b"ok\n")
        elif line and line[0] == "status":
            st = {"endpoint_node": self.names[self.target],
                  "nodes": {self.names[p]: self.role(p) for p in self.ports}, "failover_running": self.busy}
            w.write((json.dumps(st) + "\n").encode())
        else:
            w.write(b"commands: failover [LAG RESTART] | status\n")
        await w.drain()
        w.close()

    async def main(self) -> None:
        self.start_node(self.ports[0], None)
        self.start_node(self.ports[1], self.ports[0])
        await asyncio.start_server(self.client, "127.0.0.1", self.a.endpoint)
        await asyncio.start_server(self.control, "127.0.0.1", self.a.control)
        self.event(f"Replication group ready: primary {self.names[self.ports[0]]}, replica {self.names[self.ports[1]]}; "
                   f"primary endpoint on port {self.a.endpoint}")
        if self.a.upgrade_after is not None:
            await asyncio.sleep(self.a.upgrade_after)
            self.event("Engine upgrade started for the replication group")
            await self.failover(self.a.endpoint_lag, self.a.restart_after)
            self.event("Engine upgrade completed for the replication group")
        await asyncio.Event().wait()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", type=int, required=True)
    ap.add_argument("--nodes", required=True)
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--dir")
    ap.add_argument("--events")
    ap.add_argument("--upgrade-after", type=float)
    ap.add_argument("--endpoint-lag", type=float, default=90)
    ap.add_argument("--restart-after", type=float, default=20)
    a = ap.parse_args()
    m = Managed(a)
    try:
        asyncio.run(m.main())
    except KeyboardInterrupt:
        pass
    finally:
        for p in list(m.procs):
            m.stop_node(p)


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    main()
