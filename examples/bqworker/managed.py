#!/usr/bin/env python3
"""A stand-in for a managed Redis (ElastiCache-style, Multi-AZ) that runs maintenance. Clients reach Redis through
the primary endpoint. The provider updates the nodes one after another; each step fails the endpoint over to an
updated node: every open connection through the endpoint is reset, and for a moment (--switch-s) the endpoint
refuses new connections while it moves. The data stays. Every step goes to the provider's event log.

  managed.py --port ENDPOINT --node PORT --control PORT [--dir DIR] [--events FILE]
             [--maintenance-after S] [--resets N] [--every S] [--switch-s S]

The control port takes one line per connection:
  maintenance N EVERY [SWITCH]   run maintenance now: N failovers, EVERY seconds apart
  status                         whether maintenance is running, as JSON
"""
import argparse
import asyncio
import json
import shutil
import signal
import sys
import subprocess
import time
from pathlib import Path


def now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


class Managed:
    def __init__(self, a):
        self.a, self.busy, self.conns, self.server = a, False, set(), None
        self.events = open(a.events, "a", buffering=1) if a.events else None
        d = Path(a.dir or f"/tmp/managed-redis-{a.port}")
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        self.proc = subprocess.Popen(["redis-server", "--port", str(a.node), "--bind", "127.0.0.1", "--save", "",
                                      "--appendonly", "no", "--dir", str(d)], stdout=open(d / "redis.log", "w"),
                                     stderr=subprocess.STDOUT)

    def event(self, msg: str, **kw) -> None:
        line = {"ts": now(), "source": "managed-redis", "message": msg, **kw}
        print(json.dumps(line), flush=True)
        if self.events:
            self.events.write(json.dumps(line) + "\n")

    async def pipe(self, r, w) -> None:
        try:
            while data := await r.read(65536):
                w.write(data)
                await w.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    async def client(self, cr, cw) -> None:
        try:
            ur, uw = await asyncio.open_connection("127.0.0.1", self.a.node)
        except OSError:
            cw.close()
            return
        pair = (cw, uw)
        self.conns.add(pair)
        try:
            await asyncio.gather(self.pipe(cr, uw), self.pipe(ur, cw))
        finally:
            self.conns.discard(pair)

    async def listen(self) -> None:
        self.server = await asyncio.start_server(self.client, "127.0.0.1", self.a.port, reuse_address=True)

    async def failover_step(self, i: int, n: int, switch: float) -> None:
        self.server.close()
        reset = len(self.conns)
        for cw, uw in list(self.conns):
            for w in (cw, uw):
                try:
                    w.transport.abort()
                except Exception:
                    pass
        self.event(f"Failover {i} of {n}: primary endpoint moving to an updated node; open connections were reset",
                   connections_reset=reset)
        await asyncio.sleep(switch)
        await self.listen()
        self.event(f"Failover {i} of {n} complete: primary endpoint accepting connections", endpoint_unavailable_s=switch)

    async def maintenance(self, n: int, every: float, switch: float) -> None:
        if self.busy:
            return
        self.busy = True
        try:
            self.event("Maintenance started: applying the engine's service update, one node at a time", failovers=n)
            for i in range(1, n + 1):
                if i > 1:
                    await asyncio.sleep(every)
                await self.failover_step(i, n, switch)
            self.event("Maintenance finished: service update applied")
        finally:
            self.busy = False

    async def control(self, r, w) -> None:
        parts = (await r.readline()).decode().split()
        if parts[:1] == ["maintenance"]:
            n = int(parts[1]) if len(parts) > 1 else self.a.resets
            every = float(parts[2]) if len(parts) > 2 else self.a.every
            switch = float(parts[3]) if len(parts) > 3 else self.a.switch_s
            asyncio.ensure_future(self.maintenance(n, every, switch))
            w.write(b"ok\n")
        elif parts[:1] == ["status"]:
            w.write((json.dumps({"maintenance": self.busy, "connections": len(self.conns)}) + "\n").encode())
        else:
            w.write(b"unknown\n")
        await w.drain()
        w.close()

    async def main(self) -> None:
        for _ in range(100):  # wait for redis-server
            try:
                _, w = await asyncio.open_connection("127.0.0.1", self.a.node)
                w.close()
                break
            except OSError:
                await asyncio.sleep(0.1)
        await self.listen()
        await asyncio.start_server(self.control, "127.0.0.1", self.a.control, reuse_address=True)
        if self.a.maintenance_after is not None:
            await asyncio.sleep(self.a.maintenance_after)
            await self.maintenance(self.a.resets, self.a.every, self.a.switch_s)
        while self.proc.poll() is None:
            await asyncio.sleep(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--node", type=int, required=True)
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--dir")
    ap.add_argument("--events")
    ap.add_argument("--maintenance-after", type=float)
    ap.add_argument("--resets", type=int, default=3)
    ap.add_argument("--every", type=float, default=20)
    ap.add_argument("--switch-s", type=float, default=2)
    m = Managed(ap.parse_args())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the finally below stops redis-server too
    try:
        asyncio.run(m.main())
    except KeyboardInterrupt:
        pass
    finally:
        m.proc.terminate()
        try:
            m.proc.wait(5)
        except subprocess.TimeoutExpired:
            m.proc.kill()


if __name__ == "__main__":
    main()
