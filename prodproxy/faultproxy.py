"""Replay a dependency's recorded failure in front of the replica, so an incident can be reproduced any time later.

A FaultProxy is a TCP proxy that prodproxy starts on the host for one dependency (say payment). The replica is pointed at
it instead of the real dependency. It forwards traffic normally, except during the phases of its schedule:
  down: existing connections are closed and new ones are closed right after they connect (optionally after
        fail_after_ms), so gRPC/HTTP clients see the dependency as unavailable;
  slow: every chunk the client sends is delayed by latency_ms before it reaches the dependency.
It can also stand in for the network itself: with idle_timeout_s, it forgets a connection that has carried nothing for
that long, as a cloud load balancer or NAT gateway does, and answers the next packet on it with a reset (both sides).
The schedule clock starts when production-shaped load starts (begin_all), not when the replica starts, so a slow build
never makes the replica miss the incident. The schedule comes from the incident recorded in production traces
(schedule: from_production) or is written out explicitly."""
from __future__ import annotations

import asyncio
import socket
import struct
import threading
import time
from datetime import datetime, timezone

from .resolve import resolve

_proxies: dict[int, "FaultProxy"] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FaultProxy:
    def __init__(self, name: str, listen_host: str, listen_port: int, upstream: str, idle_timeout_s: float = 0):
        self.name, self.listen_host, self.listen_port = name, listen_host, listen_port
        self.idle_timeout_s = float(idle_timeout_s or 0)
        self.idle_resets = 0
        host, port = upstream.rsplit(":", 1)
        self.upstream = (host, int(port))
        self.phases: list[dict] = []
        self.t0: float | None = None
        self.events: list[str] = []
        self._conns: set = set()
        self._mode = "up"
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"faultproxy-{name}")
        self._thread.start()
        if not self._ready.wait(10):
            raise RuntimeError(f"fault proxy for {name} did not start on {listen_host}:{listen_port}")

    # --- schedule ---
    def arm(self, phases: list[dict]) -> None:
        self.phases = sorted(phases, key=lambda p: p["at_s"])
        self.t0 = None

    def begin(self) -> None:
        self.t0 = time.monotonic()
        for p in self.phases:
            self.events.append(f"{self.name}: scheduled {p['mode']} at +{p['at_s']:.0f}s for {p['for_s']:.0f}s")

    def phase(self) -> dict | None:
        if self.t0 is None:
            return None
        el = time.monotonic() - self.t0
        return next((p for p in self.phases if p["at_s"] <= el < p["at_s"] + p["for_s"]), None)

    # --- proxy ---
    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.listen_host, self.listen_port)
        self._ready.set()
        watcher = asyncio.ensure_future(self._watch())
        try:
            async with self._server:
                await self._server.serve_forever()
        except asyncio.CancelledError:
            pass
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            p = self.phase()
            mode = p["mode"] if p else "up"
            if mode != self._mode:
                self.events.append(f"{_now()} {self.name}: {self._mode} -> {mode}")
                self._mode = mode
                if mode == "down":  # long-lived connections (gRPC/HTTP2) must break too, or clients never notice
                    for w in list(self._conns):
                        w.transport.abort()
            await asyncio.sleep(0.2)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        p = self.phase()
        if p and p["mode"] == "down":
            if p.get("fail_after_ms"):
                await asyncio.sleep(p["fail_after_ms"] / 1000)
            writer.transport.abort()
            return
        try:
            ur, uw = await asyncio.open_connection(*self.upstream)
        except OSError:
            writer.transport.abort()
            return
        self._conns.update({writer, uw})
        last = [time.monotonic()]

        def reset() -> None:  # an idle-timed-out connection: the next packet gets a TCP reset, on both sides
            for w in (writer, uw):
                sock = w.get_extra_info("socket")
                if sock is not None:
                    try:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    except OSError:
                        pass
                w.transport.abort()

        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, delay: bool) -> None:
            try:
                while data := await src.read(65536):
                    if self.idle_timeout_s and time.monotonic() - last[0] > self.idle_timeout_s:
                        self.idle_resets += 1
                        self.events.append(f"{_now()} {self.name}: reset a connection idle for "
                                           f"{time.monotonic() - last[0]:.0f}s (idle timeout {self.idle_timeout_s:g}s)")
                        reset()
                        return
                    last[0] = time.monotonic()
                    ph = self.phase()
                    if delay and ph and ph["mode"] == "slow":
                        await asyncio.sleep(ph.get("latency_ms", 0) / 1000)
                    dst.write(data)
                    await dst.drain()
            except (ConnectionError, OSError, asyncio.CancelledError):
                pass
            finally:
                dst.transport.abort()

        await asyncio.gather(pipe(reader, uw, True), pipe(ur, writer, False))
        self._conns.difference_update({writer, uw})

    def stop(self) -> None:
        def _close():
            for w in list(self._conns):
                w.transport.abort()
            self._server.close()
            for t in asyncio.all_tasks(self._loop):
                t.cancel()
        self._loop.call_soon_threadsafe(_close)


def _phases_from_production(f: dict, incidents: dict, duration_s: int) -> tuple[list[dict], str]:
    op = f.get("client_operation")
    prof = incidents.get(op) if op else None
    if not prof or not prof.get("incidents"):
        return [], f"{f['dependency']}: no recorded incident for {op or '(client_operation not set)'}; forwarding only"
    inc = max(prof["incidents"], key=lambda i: i["duration_s"])
    at = float(f.get("start_after_s", 10))
    compress = float(f.get("compress", 1.0))
    room = max(5.0, duration_s * float(f.get("max_share", 0.6)) - at)  # leave time after the incident to see recovery
    dur = min(inc["duration_s"] / compress, room)
    phase = {"at_s": at, "for_s": dur, "mode": inc["mode"],
             "fail_after_ms": inc.get("fail_after_ms") or 0, "latency_ms": inc.get("latency_ms") or 0}
    return [phase], (f"{f['dependency']}: replaying recorded incident on {op} ({inc['mode']} {inc['start']} -> {inc['end']}, "
                     f"{inc['duration_s']} s) as {inc['mode']} from +{at:.0f}s for {dur:.0f}s of load")


def ensure(answers: dict, store) -> list[FaultProxy]:
    """Start (once) the fault proxies the answers file asks for; they forward normally until a replay begins."""
    out = []
    for f in answers.get("replica", {}).get("faults", []) or []:
        port = int(f["listen_port"])
        fp = _proxies.get(port)
        if fp is None:
            upstream = resolve(f["upstream"])
            fp = FaultProxy(f["dependency"], f.get("listen_host", "0.0.0.0"), port, upstream, f.get("idle_timeout_s", 0))
            _proxies[port] = fp
            store.run(0, "fault-proxy", f"{f['dependency']}: listening on {fp.listen_host}:{port}, forwarding to {upstream}"
                      + (f"; connections idle over {fp.idle_timeout_s:g}s are reset" if fp.idle_timeout_s else ""))
        out.append(fp)
    return out


def begin_all(answers: dict, store, duration_s: int) -> None:
    """Arm every fault proxy for one replay and start its clock now (the load is about to start)."""
    faults = answers.get("replica", {}).get("faults", []) or []
    incidents = store.latest("traces").get("dependency_incidents", {}) if faults else {}
    for f, fp in zip(faults, ensure(answers, store)):
        sched = f.get("schedule", "from_production")
        if sched == "from_production":
            phases, note = _phases_from_production(f, incidents, duration_s)
        elif sched in (None, "none", "off"):
            phases, note = [], f"{f['dependency']}: no faults this replay"
        else:
            phases = [{"at_s": float(p["at_s"]), "for_s": float(p["for_s"]), "mode": p.get("mode", "down"),
                       "fail_after_ms": p.get("fail_after_ms", 0), "latency_ms": p.get("latency_ms", 0)} for p in sched]
            note = f"{f['dependency']}: explicit schedule {phases}"
        fp.arm(phases)
        fp.begin()
        store.run(0, "fault", note)


def drain_events(store) -> list[str]:
    """Write what each fault proxy did during the replay into the harness log."""
    out = []
    for fp in _proxies.values():
        evs, fp.events = fp.events, []
        for e in evs:
            store.run(0, "fault", e)
        out += evs
        fp.arm([])  # back to plain forwarding between replays
    return out


def stop_all() -> None:
    for fp in _proxies.values():
        fp.stop()
    _proxies.clear()
