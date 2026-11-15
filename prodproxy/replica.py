"""The harness loop: get the service running locally, then hit it with production-shaped load at laptop scale.

It retries with simple, logged remedies (port in use -> next port; missing deps -> sync) until the replica is
healthy or it runs out of attempts. Containers are used when podman/docker exist; otherwise local processes."""
from __future__ import annotations

import asyncio
import os
import random
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import yaml

from .store import Store


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def container_runtime() -> str | None:
    return next((r for r in ("podman", "docker") if shutil.which(r)), None)


class Replica:
    def __init__(self, spec: dict, store: Store, workdir: Path):
        self.spec, self.store, self.workdir = spec, store, workdir.resolve()  # absolute: the replica runs in another cwd
        self.procs: list[subprocess.Popen] = []
        self.port = int(spec["port"])

    def _traced(self, cmd: str, env: dict) -> str:
        """Run the service under an OpenTelemetry agent, no code changes: opentelemetry-instrument for Python,
        the OpenTelemetry Java agent (-javaagent) for JVM services."""
        t = self.spec.get("tracing") or {}
        if not t:
            return cmd
        env.update({"OTEL_SERVICE_NAME": t.get("service_name", "replica"), "OTEL_TRACES_EXPORTER": "otlp",
                    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf", "OTEL_EXPORTER_OTLP_ENDPOINT": t.get("store", "http://127.0.0.1:4318"),
                    "OTEL_METRICS_EXPORTER": "none", "OTEL_LOGS_EXPORTER": "none", "OTEL_BSP_SCHEDULE_DELAY": "1000"})
        if t.get("agent") == "java":
            env["JAVA_TOOL_OPTIONS"] = (env.get("JAVA_TOOL_OPTIONS", "") + f" -javaagent:{t['jar']}").strip()
            return cmd
        pkgs = ["opentelemetry-distro", "opentelemetry-exporter-otlp-proto-http", *t.get("instrumentations", [])]
        env.pop("VIRTUAL_ENV", None)  # don't leak prodproxy's own venv into the service
        rest = cmd[len("uv run "):] if cmd.startswith("uv run ") else cmd
        # console scripts (uvicorn, gunicorn...) are pinned to the project's interpreter, which can't see the agent;
        # `python -m` runs them on the interpreter that has both the project and the agent
        first = rest.split()[0]
        if first in ("uvicorn", "gunicorn", "flask", "celery", "hypercorn", "daphne"):
            rest = "python -m " + rest
        if cmd.startswith("uv run "):  # add the agent without touching the project's own dependencies
            return "uv run " + " ".join(f"--with {p}" for p in pkgs) + " opentelemetry-instrument " + rest
        return "opentelemetry-instrument " + rest

    def _start(self) -> None:
        env = {**os.environ, **{k: str(v) for k, v in self.spec.get("env", {}).items()}}
        state = self.workdir / "state"
        state.mkdir(parents=True, exist_ok=True)
        env.setdefault("SLM_STATE_DIR", str(state))
        cmd = self._traced(self.spec["start"].format(port=self.port), env)
        self.store.run(0, "start", cmd)
        log = open(self.workdir / "replica.log", "a")
        self.procs.append(subprocess.Popen(cmd, shell=True, cwd=self.spec["cwd"], env=env, stdout=log, stderr=subprocess.STDOUT))

    def _healthy(self, timeout_s: float) -> bool:
        url = f"http://127.0.0.1:{self.port}{self.spec.get('health', '/healthz')}"
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            if any(p.poll() is not None for p in self.procs):
                return False
            time.sleep(0.5)
        return False

    def stop(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
        self.procs = []

    def up(self, attempts: int = 4) -> bool:
        for attempt in range(1, attempts + 1):
            if not port_free(self.port):
                self.store.run(attempt, "remedy", f"port {self.port} busy, moving to {self.port + 1}")
                self.port += 1
                continue
            self._start()
            if self._healthy(self.spec.get("health_timeout_s", 60)):
                self.store.run(attempt, "healthy", {"port": self.port, "mode": "process", "container_runtime": container_runtime(),
                                                    "traced": bool(self.spec.get("tracing"))})
                return True
            tail = (self.workdir / "replica.log").read_text(errors="ignore")[-600:]
            self.stop()
            if "No module named" in tail or "ModuleNotFoundError" in tail:
                self.store.run(attempt, "remedy", "missing python deps -> uv sync")
                subprocess.run("uv sync", shell=True, cwd=self.spec["cwd"])
            else:
                self.store.run(attempt, "failed", tail)
        return False


def load_bodies(load: dict, shape: dict, n: int) -> list[dict]:
    """Synthetic requests shaped like production: payload sizes follow the observed distribution."""
    corpus = [c[load["corpus_field"]] for c in yaml.safe_load(Path(load["corpus"]).read_text())]
    sizes = shape.get("payload_chars") or {}
    lo, mid, hi = sizes.get("p10") or 200, sizes.get("p50") or 400, sizes.get("p90") or 800
    out = []
    for _ in range(n):
        target = int(random.triangular(lo, hi, mid))
        text = ""
        while len(text) < target:
            text += random.choice(corpus).strip() + " "
        out.append({load["field"]: text[:target]})
    return out


async def _fire(url: str, bodies: list[dict], rps: float, concurrency: int) -> list[tuple[int, float]]:
    sem = asyncio.Semaphore(concurrency)
    results: list[tuple[int, float]] = []
    async with httpx.AsyncClient(timeout=120) as client:
        async def one(b):
            async with sem:
                t = time.perf_counter()
                try:
                    r = await client.post(url, json=b)
                    results.append((r.status_code, (time.perf_counter() - t) * 1000))
                except httpx.HTTPError:
                    results.append((0, (time.perf_counter() - t) * 1000))
        tasks = []
        for b in bodies:
            tasks.append(asyncio.create_task(one(b)))
            await asyncio.sleep(1 / rps)
        await asyncio.gather(*tasks)
    return results


def run_load(port: int, load: dict, shape: dict, scale: float, duration_s: int) -> dict:
    """Production rate x scale, for duration_s seconds."""
    rps = max(0.05, (shape.get("mean_rps") or 0.2) * scale)
    n = max(5, int(rps * duration_s))
    bodies = load_bodies(load, shape, n)
    res = asyncio.run(_fire(f"http://127.0.0.1:{port}{load['path']}", bodies, rps, load.get("concurrency", 2)))
    lat = sorted(ms for _, ms in res)
    ok = [s for s, _ in res if 200 <= s < 300]
    pick = lambda p: round(lat[min(len(lat) - 1, int(p * (len(lat) - 1)))]) if lat else None
    return {"requests": len(res), "target_rps": round(rps, 3), "ok": len(ok), "error_rate": round(1 - len(ok) / len(res), 3) if res else None,
            "latency_ms": {"p50": pick(.5), "p95": pick(.95), "max": round(lat[-1]) if lat else None}}
