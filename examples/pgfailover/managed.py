#!/usr/bin/env python3
"""A stand-in for a managed PostgreSQL cluster (Aurora-style): two instances, a writer and a reader kept in sync by
streaming replication, behind a cluster (writer) endpoint. Like a DNS name, the endpoint sends each new connection
to the instance it currently names; a connection that is already open stays on the instance it reached.

  managed.py --endpoint PORT --nodes PORT_A,PORT_B --control PORT [--dir DIR] [--events FILE] [--database NAME]
             [--failover-after S] [--endpoint-lag S]

The control port takes one line per connection:
  failover LAG   fail over now: the writer reboots, the reader is promoted to writer, the old writer comes back as a
                 reader of the new one, and the cluster endpoint names the new writer LAG seconds after the start
  status         the instances' roles and the instance the endpoint names, as JSON
With --failover-after S it runs one failover by itself, S seconds after starting, as the provider's maintenance
would. Every step is written to --events as JSON lines, as the provider's event log shows them.
Needs PostgreSQL's server programs (initdb, pg_ctl, pg_basebackup, postgres) on PATH or in PG_BIN.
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


def tool(name: str) -> str:
    d = os.environ.get("PG_BIN")
    return str(Path(d) / name) if d else (shutil.which(name) or name)


def run(*cmd: str, timeout: float = 60) -> None:
    r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"{' '.join(cmd)} failed: {(r.stderr or r.stdout).strip()[-400:]}")


class Managed:
    def __init__(self, a):
        self.a = a
        self.ports = [int(p) for p in a.nodes.split(",")]
        self.names = {self.ports[0]: "db-1", self.ports[1]: "db-2"}
        self.writer = self.target = self.ports[0]
        self.dir = Path(a.dir or f"/tmp/managed-pg-{a.endpoint}")
        self.events = open(a.events, "a", buffering=1) if a.events else None
        self.busy = False

    def event(self, msg: str, **kw) -> None:
        line = {"ts": now(), "source": "managed-postgres", "message": msg, **kw}
        print(json.dumps(line), flush=True)
        if self.events:
            self.events.write(json.dumps(line) + "\n")

    def data(self, port: int) -> Path:
        return self.dir / self.names[port]

    def start(self, port: int) -> None:
        d = self.data(port)
        run(tool("pg_ctl"), "-D", str(d), "-l", str(self.dir / f"{self.names[port]}.log"), "-w", "-t", "60", "-o",
            f"-p {port} -k {self.dir} -h 127.0.0.1", "start")

    def stop(self, port: int, mode: str = "fast") -> None:
        subprocess.run([tool("pg_ctl"), "-D", str(self.data(port)), "-m", mode, "-w", "-t", "30", "stop"],
                       capture_output=True, timeout=60)

    def as_reader_of(self, port: int, writer: int) -> None:
        d = self.data(port)
        shutil.rmtree(d, ignore_errors=True)
        run(tool("pg_basebackup"), "-h", "127.0.0.1", "-p", str(writer), "-U", "postgres", "-D", str(d), "-R",
            "-X", "stream", "-c", "fast")
        self.start(port)

    def setup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        a = self.data(self.ports[0])
        run(tool("initdb"), "-D", str(a), "-U", "postgres", "-A", "trust", "--no-sync")
        with open(a / "postgresql.conf", "a") as f:
            f.write("\nwal_level = replica\nmax_wal_senders = 8\nhot_standby = on\nfsync = off\n"
                    "synchronous_commit = on\nmax_connections = 200\n")
        self.start(self.ports[0])
        if self.a.database:
            run(tool("psql"), "-h", "127.0.0.1",
                "-p", str(self.ports[0]), "-U", "postgres", "-d", "postgres", "-qc", f'CREATE DATABASE "{self.a.database}"')
        self.as_reader_of(self.ports[1], self.ports[0])

    def role(self, port: int) -> str:
        r = subprocess.run([tool("psql"), "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", "postgres",
                            "-tAc", "select pg_is_in_recovery()"], capture_output=True, text=True, timeout=5)
        return {"f": "writer", "t": "reader"}.get(r.stdout.strip(), "down")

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

    async def failover(self, lag: float) -> None:
        if self.busy:
            return
        self.busy = True
        t0 = time.time()
        old, new = self.writer, next(p for p in self.ports if p != self.writer)
        self.event(f"Started failover of DB cluster to DB instance {self.names[new]}", instance=self.names[new])
        await asyncio.to_thread(self.stop, old)
        self.event(f"DB instance {self.names[old]} restarted", instance=self.names[old])
        await asyncio.to_thread(run, tool("pg_ctl"), "-D", str(self.data(new)), "-w", "-t", "60", "promote")
        self.writer = new
        self.event(f"Completed failover to DB instance: {self.names[new]}; it is now the writer", writer=self.names[new])
        await asyncio.to_thread(self.as_reader_of, old, new)
        self.event(f"DB instance {self.names[old]} is available as a reader", reader=self.names[old])
        await asyncio.sleep(max(0.0, lag - (time.time() - t0)))
        self.target = new
        self.event(f"Cluster endpoint now resolves to DB instance {self.names[new]}", endpoint_instance=self.names[new])
        self.busy = False

    async def control(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        line = (await r.readline()).decode().split()
        if line and line[0] == "failover":
            lag = float(line[1]) if len(line) > 1 else self.a.endpoint_lag
            asyncio.create_task(self.failover(lag))
            w.write(b"ok\n")
        elif line and line[0] == "status":
            roles = await asyncio.to_thread(lambda: {self.names[p]: self.role(p) for p in self.ports})
            st = {"endpoint_instance": self.names[self.target], "instances": roles, "failover_running": self.busy}
            w.write((json.dumps(st) + "\n").encode())
        else:
            w.write(b"commands: failover [LAG] | status\n")
        await w.drain()
        w.close()

    async def main(self) -> None:
        await asyncio.to_thread(self.setup)
        await asyncio.start_server(self.client, "127.0.0.1", self.a.endpoint)
        await asyncio.start_server(self.control, "127.0.0.1", self.a.control)
        self.event(f"DB cluster available: writer {self.names[self.ports[0]]}, reader {self.names[self.ports[1]]}")
        if self.a.failover_after is not None:
            await asyncio.sleep(self.a.failover_after)
            self.event("Maintenance started for the DB cluster (operating system upgrade)")
            await self.failover(self.a.endpoint_lag)
            self.event("Maintenance completed for the DB cluster")
        await asyncio.Event().wait()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", type=int, required=True)
    ap.add_argument("--nodes", required=True)
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--dir")
    ap.add_argument("--events")
    ap.add_argument("--database")
    ap.add_argument("--failover-after", type=float)
    ap.add_argument("--endpoint-lag", type=float, default=45)
    a = ap.parse_args()
    m = Managed(a)
    try:
        asyncio.run(m.main())
    except KeyboardInterrupt:
        pass
    finally:
        for p in m.ports:
            m.stop(p, "immediate")


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    main()
