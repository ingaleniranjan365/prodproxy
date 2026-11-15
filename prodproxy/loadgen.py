"""Configurable load against a local service. Profiles:
  steady: constant rate          ramp: 0 -> rate over the run
  spike:  base rate with a 5x burst in the middle third
  prod:   the rate and payload sizes learned from production logs
"""
from __future__ import annotations

import asyncio
import random
import threading
import time
import dataclasses
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml

PROFILES = ("steady", "ramp", "spike", "prod")


@dataclass
class LoadSpec:
    target: str                 # e.g. http://127.0.0.1:8190
    path: str = "/match"
    field: str = "jd"
    corpus: str = ""
    corpus_field: str = "text"
    profile: str = "steady"
    rps: float = 0.5
    duration_s: int = 60
    concurrency: int = 2
    sizes: dict = dataclasses.field(default_factory=lambda: {"p10": 200, "p50": 400, "p90": 800})


@dataclass
class LoadStatus:
    running: bool = False
    sent: int = 0
    ok: int = 0
    errors: int = 0
    latencies_ms: list = dataclasses.field(default_factory=list)
    started: float = 0.0
    spec: dict = dataclasses.field(default_factory=dict)

    def summary(self) -> dict:
        lat = sorted(self.latencies_ms)
        pick = lambda p: round(lat[min(len(lat) - 1, int(p * (len(lat) - 1)))]) if lat else None
        return {"running": self.running, "sent": self.sent, "ok": self.ok, "errors": self.errors,
                "elapsed_s": round(time.time() - self.started, 1) if self.started else 0,
                "p50_ms": pick(.5), "p95_ms": pick(.95), "spec": self.spec}


def rate_at(spec: LoadSpec, t: float) -> float:
    f = t / max(spec.duration_s, 1)
    if spec.profile == "ramp":
        return max(0.05, spec.rps * f)
    if spec.profile == "spike":
        return spec.rps * (5 if 1 / 3 <= f < 2 / 3 else 1)
    return spec.rps


def bodies(spec: LoadSpec):
    corpus = [c[spec.corpus_field] for c in yaml.safe_load(Path(spec.corpus).read_text())] if spec.corpus else ["load test " * 40]
    lo, mid, hi = spec.sizes.get("p10") or 200, spec.sizes.get("p50") or 400, spec.sizes.get("p90") or 800
    while True:
        target = int(random.triangular(lo, hi, mid))
        text = ""
        while len(text) < target:
            text += random.choice(corpus).strip() + " "
        yield {spec.field: text[:target]}


async def _run(spec: LoadSpec, status: LoadStatus) -> None:
    sem = asyncio.Semaphore(spec.concurrency)
    gen = bodies(spec)
    url = spec.target.rstrip("/") + spec.path
    async with httpx.AsyncClient(timeout=120) as client:
        async def one(body):
            async with sem:
                t = time.perf_counter()
                try:
                    r = await client.post(url, json=body)
                    status.ok += 200 <= r.status_code < 300
                    status.errors += not (200 <= r.status_code < 300)
                except httpx.HTTPError:
                    status.errors += 1
                status.latencies_ms.append((time.perf_counter() - t) * 1000)
        tasks, t0 = [], time.time()
        while status.running and (elapsed := time.time() - t0) < spec.duration_s:
            tasks.append(asyncio.create_task(one(next(gen))))
            status.sent += 1
            await asyncio.sleep(1 / rate_at(spec, elapsed))
        await asyncio.gather(*tasks)


def run(spec: LoadSpec, status: LoadStatus | None = None) -> LoadStatus:
    status = status or LoadStatus()
    status.running, status.started, status.spec = True, time.time(), spec.__dict__.copy()
    try:
        asyncio.run(_run(spec, status))
    finally:
        status.running = False
    return status


def run_in_background(spec: LoadSpec, status: LoadStatus) -> threading.Thread:
    th = threading.Thread(target=run, args=(spec, status), daemon=True)
    th.start()
    return th
