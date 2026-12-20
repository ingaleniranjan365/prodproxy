#!/usr/bin/env python3
"""A TCP load balancer stand-in that forgets idle connections: a connection that carried nothing for IDLE seconds gets a
reset (both sides) on its next packet, as an AWS Network Load Balancer or a NAT gateway does. Production and the judge
use it; prodproxy's replica uses prodproxy's own fault proxy instead.

  lb.py LISTEN_PORT UPSTREAM_HOST:PORT IDLE_SECONDS [COUNT_FILE]
COUNT_FILE, if given, holds the number of resets so far.
"""
import asyncio
import socket
import struct
import sys
import time

listen, upstream, idle = int(sys.argv[1]), sys.argv[2], float(sys.argv[3])
count_file = sys.argv[4] if len(sys.argv) > 4 else None
uh, up = upstream.rsplit(":", 1)
resets = 0


def rst(w: asyncio.StreamWriter) -> None:
    s = w.get_extra_info("socket")
    if s is not None:
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except OSError:
            pass
    w.transport.abort()


async def handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    global resets
    try:
        ur, uw = await asyncio.open_connection(uh, int(up))
    except OSError:
        w.transport.abort()
        return
    last = [time.monotonic()]
    done = [False]

    async def pipe(src, dst):
        global resets
        try:
            while data := await src.read(65536):
                if done[0]:
                    return
                if time.monotonic() - last[0] > idle:
                    done[0] = True
                    resets += 1
                    if count_file:
                        open(count_file, "w").write(str(resets))
                    rst(w)
                    rst(uw)
                    return
                last[0] = time.monotonic()
                dst.write(data)
                await dst.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            dst.transport.abort()

    await asyncio.gather(pipe(r, uw), pipe(ur, w))


async def main() -> None:
    srv = await asyncio.start_server(handle, "127.0.0.1", listen)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
