#!/usr/bin/env python3
"""A stand-in for a managed ClickHouse's proxy layer (ClickHouse Cloud-style): clients connect to the proxy, which
forwards to the server. During a scaling event the proxy pods are replaced: connections that were open stop being
served, while new connections work at once. A drained connection does one of two things, as reported for real
proxies: the next request on it gets a reset (the client sees EOF or "connection reset"), or it is kept open with
nothing behind it, so a request on it gets no answer at all.

  scaleproxy.py --listen PORT --upstream HOST:PORT --control PORT [--events FILE] [--scale-every S] [--first-after S]

The control port takes one line: `scale` (run a scaling event now) or `status`. With --scale-every the proxy scales by
itself, first after --first-after seconds. Each event is written to --events as JSON lines, as the provider's event
log would show it.
"""
import argparse
import asyncio
import json
import socket
import struct
import time


def now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


class Proxy:
    def __init__(self, a):
        self.a = a
        self.uh, self.up = a.upstream.rsplit(":", 1)
        self.conns: dict[int, dict] = {}
        self.next_id = 0
        self.events = open(a.events, "a", buffering=1) if a.events else None
        self.generation = 1

    def event(self, msg: str, **kw) -> None:
        line = {"ts": now(), "source": "managed-clickhouse", "message": msg, **kw}
        print(json.dumps(line), flush=True)
        if self.events:
            self.events.write(json.dumps(line) + "\n")

    @staticmethod
    def rst(w: asyncio.StreamWriter) -> None:
        s = w.get_extra_info("socket")
        if s is not None:
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            except OSError:
                pass
        w.transport.abort()

    async def handle(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        try:
            ur, uw = await asyncio.open_connection(self.uh, int(self.up))
        except OSError:
            cw.transport.abort()
            return
        cid, self.next_id = self.next_id, self.next_id + 1
        st = {"mode": "live", "uw": uw, "cw": cw}
        self.conns[cid] = st

        async def up():  # client -> server
            try:
                while data := await cr.read(65536):
                    if st["mode"] == "reset":
                        self.rst(cw)
                        return
                    if st["mode"] == "hang":
                        continue  # swallowed: nothing behind this connection any more
                    uw.write(data)
                    await uw.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                if st["mode"] == "live":
                    uw.transport.abort()

        async def down():  # server -> client
            try:
                while data := await ur.read(65536):
                    if st["mode"] != "live":
                        return
                    cw.write(data)
                    await cw.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                if st["mode"] == "live":
                    cw.transport.abort()

        try:
            await asyncio.gather(up(), down())
        finally:
            self.conns.pop(cid, None)

    def scale(self) -> int:
        n = 0
        for i, (cid, st) in enumerate(sorted(self.conns.items())):
            if st["mode"] != "live":
                continue
            st["mode"] = "reset" if i % 2 == 0 else "hang"
            st["uw"].transport.abort()  # the old pod's connection to the server goes away
            n += 1
        self.generation += 1
        self.event(f"Scaling: proxy pods replaced (generation {self.generation}); {n} open client connections drained "
                   "without being closed", drained=n)
        return n

    async def control(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        cmd = (await r.readline()).decode().strip()
        if cmd == "scale":
            w.write(f"drained {self.scale()}\n".encode())
        elif cmd == "status":
            modes: dict[str, int] = {}
            for st in self.conns.values():
                modes[st["mode"]] = modes.get(st["mode"], 0) + 1
            w.write((json.dumps({"connections": modes, "generation": self.generation}) + "\n").encode())
        else:
            w.write(b"commands: scale | status\n")
        await w.drain()
        w.close()

    async def main(self) -> None:
        await asyncio.start_server(self.handle, "127.0.0.1", self.a.listen)
        await asyncio.start_server(self.control, "127.0.0.1", self.a.control)
        self.event(f"Service ready: proxy layer in front of ClickHouse on port {self.a.listen}")
        if self.a.scale_every:
            await asyncio.sleep(self.a.first_after)
            while True:
                self.scale()
                await asyncio.sleep(self.a.scale_every)
        await asyncio.Event().wait()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=int, required=True)
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--events")
    ap.add_argument("--scale-every", type=float)
    ap.add_argument("--first-after", type=float, default=60)
    a = ap.parse_args()
    try:
        asyncio.run(Proxy(a).main())
    except KeyboardInterrupt:
        pass
