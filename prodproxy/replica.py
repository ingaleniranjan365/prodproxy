"""The harness loop: get the service running locally, then hit it with production-shaped load at laptop scale.

It retries with simple, logged remedies (port in use -> next port; missing deps -> sync) until the replica is
healthy or it runs out of attempts. Containers are used when podman/docker exist; otherwise local processes."""
from __future__ import annotations

import asyncio
import os
import random
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import httpx
import yaml

from .resolve import resolve
from .store import Store


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def container_runtime() -> str | None:
    return next((r for r in ("podman", "docker") if shutil.which(r)), None)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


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
        if t.get("agent") in ("sdk", "none"):  # the service already has an OpenTelemetry SDK (Go, .NET, Rust...): env only
            return cmd
        if t.get("agent") == "otel-attach":  # a project with no OpenTelemetry: otel-attach writes its wrapper, no code edits
            return self._otel_attach(cmd, env, t)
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

    def _otel_attach(self, cmd: str, env: dict, t: dict) -> str:
        """Run otel-attach (github.com/ingaleniranjan365/otel-attach) on the replica's copy in host mode: it detects the
        language and writes .observability/ with otel.env and run-with-otel.sh, which starts the usual command with
        OpenTelemetry attached (Java agent, opentelemetry-instrument, Node's auto-instrumentations). Its default OTLP
        endpoint, localhost:4318, is prodproxy's trace store. PRODPROXY_OTEL_ATTACH overrides the command."""
        tool = os.environ.get("PRODPROXY_OTEL_ATTACH") or "uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach"
        cwd = Path(self.spec["cwd"])
        svc = f" --service {t['service']}" if t.get("service") else ""
        r = subprocess.run(f"{tool} attach . --mode host --without jaeger,prometheus,opensearch,grafana --force{svc}",
                           shell=True, cwd=cwd, capture_output=True, text=True, timeout=300)
        wrappers = sorted(cwd.glob(".observability/**/run-with-otel.sh"))
        wrapper = next((w for w in wrappers if t.get("service") and w.parent.name == t["service"]), wrappers[0] if wrappers else None)
        if r.returncode != 0 or wrapper is None:
            self.store.run(0, "otel-attach", {"ok": False, "detail": (r.stderr or r.stdout)[-600:]})
            return cmd  # the replica still runs, without traces
        self.store.run(0, "otel-attach", {"ok": True, "wrapper": str(wrapper.relative_to(cwd))})
        env.setdefault("OTEL_SERVICE_NAME", t.get("service_name", "replica"))
        return f"bash {wrapper} {cmd}"

    def _sidecars(self, env: dict) -> None:
        """replica.sidecars: what production puts between the service and its dependencies (a connection pooler such as
        PgBouncer, a proxy), started with production's settings before the service and stopped with it. Each is
        {name, start, port}; the service starts once every sidecar's port accepts connections."""
        for sc in self.spec.get("sidecars") or []:
            cmd = resolve(sc["start"])
            self.store.run(0, "sidecar", f"{sc.get('name', 'sidecar')}: {cmd}")
            log = open(self.workdir / f"sidecar-{sc.get('name', 'sidecar')}.log", "a")
            self.procs.append(subprocess.Popen(cmd, shell=True, cwd=self.spec["cwd"], env=env, stdout=log,
                                               stderr=subprocess.STDOUT, start_new_session=True))
            port, end = int(sc["port"]), time.time() + float(sc.get("timeout_s", 30))
            while time.time() < end and port_free(port):
                time.sleep(0.3)
            if port_free(port):
                self.store.run(0, "sidecar", f"{sc.get('name', 'sidecar')} isn't listening on {port} after starting")

    def _start(self) -> None:
        # an env value naming the replica's port follows it when up() moves to a free port
        planned = str(resolve(self.spec.get("port", self.port)))
        own = {k: str(v).replace("{port}", str(self.port)) for k, v in resolve(self.spec.get("env", {})).items()}
        own = {k: (str(self.port) if v == planned else v) for k, v in own.items()}
        env = {**os.environ, **own}
        self._sidecars(env)
        state = self.workdir / "state"
        state.mkdir(parents=True, exist_ok=True)
        env.setdefault("SLM_STATE_DIR", str(state))
        cmd = self._traced(resolve(self.spec["start"]).replace("{port}", str(self.port)), env)
        self.store.run(0, "start", cmd)
        log = open(self.workdir / "replica.log", "a")
        # own process group: stop() must reach the service, not just the shell that started it
        self.procs.append(subprocess.Popen(cmd, shell=True, cwd=self.spec["cwd"], env=env, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True))

    def _check(self) -> bool:
        """health: an HTTP path (default /healthz), `tcp` (the port accepts connections, e.g. gRPC), or
        `cmd: <shell command>` (healthy when it exits 0, e.g. grpc_health_probe inside the replica's container)."""
        h = str(self.spec.get("health", "/healthz"))
        if h == "tcp":
            return not port_free(self.port)
        if h.startswith("cmd:"):
            r = subprocess.run(h[4:].strip().replace("{port}", str(self.port)), shell=True, cwd=self.spec["cwd"],
                               capture_output=True, timeout=20)
            return r.returncode == 0
        try:
            return httpx.get(f"http://127.0.0.1:{self.port}{h}", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def _shell(self, what: str, cmd: str, timeout: int = 1800) -> bool:
        """A setup step (build, cleanup): logged, output kept in replica.log."""
        self.store.run(0, what, cmd)
        with open(self.workdir / "replica.log", "a") as log:
            try:
                r = subprocess.run(cmd, shell=True, cwd=self.spec["cwd"], stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
            except subprocess.TimeoutExpired:
                self.store.run(0, "failed", f"{what} timed out after {timeout}s")
                return False
        if r.returncode != 0:
            self.store.run(0, "failed", f"{what} exited {r.returncode}: " + (self.workdir / "replica.log").read_text(errors="ignore")[-600:])
        return r.returncode == 0

    def _healthy(self, timeout_s: float) -> bool:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                if self._check():
                    return True
            except subprocess.TimeoutExpired:
                pass
            if any(p.poll() is not None for p in self.procs):
                return False
            time.sleep(0.5)
        return False

    def stop(self) -> None:
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            # the shell that started the service can exit while the service itself ignores SIGTERM or is still
            # shutting down, so wait for the whole process group, not just the shell
            end = time.time() + 10
            while time.time() < end and _group_alive(p.pid):
                p.poll()
                time.sleep(0.2)
            if _group_alive(p.pid):
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                    time.sleep(0.5)
                except ProcessLookupError:
                    pass
            p.poll()
        self.procs = []
        if self.spec.get("cleanup"):  # e.g. remove the replica's container so the next start can reuse the name
            subprocess.run(self.spec["cleanup"], shell=True, cwd=self.spec["cwd"], capture_output=True)

    def up(self, attempts: int = 4) -> bool:
        if self.spec.get("build") and not self._shell("build", resolve(self.spec["build"])):
            return False
        for attempt in range(1, attempts + 1):
            if self.spec.get("cleanup"):
                subprocess.run(self.spec["cleanup"], shell=True, cwd=self.spec["cwd"], capture_output=True)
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
    sizes = shape.get("payload_size") or shape.get("payload_chars") or {}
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
    pick = lambda p: round(lat[min(len(lat) - 1, int(round(p * (len(lat) - 1))))]) if lat else None
    return {"requests": len(res), "target_rps": round(rps, 3), "ok": len(ok), "error_rate": round(1 - len(ok) / len(res), 3) if res else None,
            "latency_ms": {"p50": pick(.5), "p95": pick(.95), "max": round(lat[-1]) if lat else None}}


def run_script_load(port: int, load: dict, shape: dict, scale: float, duration_s: int, cwd: str) -> dict:
    """Load from an external script, for protocols the built-in HTTP generator can't speak (gRPC, queues...).
    The script gets REPLICA_ADDR, RPS, DURATION_S and CONCURRENCY (plus load.env, placeholders resolved) and must
    print one JSON line last: {"requests", "ok", "latencies_ms": [...]} or a ready summary with "latency_ms"."""
    import json
    rps = max(0.05, (shape.get("mean_rps") or load.get("rps", 0.5)) * scale)
    env = {**os.environ, **{k: str(v) for k, v in resolve(load.get("env", {})).items()},
           "REPLICA_ADDR": f"127.0.0.1:{port}", "RPS": str(round(rps, 3)), "DURATION_S": str(duration_s),
           "CONCURRENCY": str(load.get("concurrency", 2)), "PRODPROXY_ROOT": str(Path(__file__).resolve().parents[1])}
    r = subprocess.run(load["script"], shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=duration_s + 600)
    last = next((ln for ln in reversed(r.stdout.strip().splitlines()) if ln.startswith("{")), None)
    if r.returncode != 0 or not last:
        return {"requests": 0, "ok": 0, "error_rate": None, "target_rps": round(rps, 3),
                "script_error": (r.stderr or r.stdout)[-800:], "exit_code": r.returncode}
    out = json.loads(last)
    if "latency_ms" not in out:
        lat = sorted(out.get("latencies_ms", []))
        pick = lambda p: round(lat[min(len(lat) - 1, int(round(p * (len(lat) - 1))))]) if lat else None
        n, ok = out.get("requests", len(lat)), out.get("ok", 0)
        out = {"requests": n, "target_rps": round(rps, 3), "ok": ok, "error_rate": round(1 - ok / n, 3) if n else None,
               "latency_ms": {"p50": pick(.5), "p95": pick(.95), "max": round(lat[-1]) if lat else None},
               **({"errors": out["errors"]} if out.get("errors") else {}),
               # anything else the script reports (a replayed incident's own numbers, notes) is kept as it is
               **{k: v for k, v in out.items() if k not in ("requests", "ok", "latencies_ms", "errors", "target_rps")}}
    return out
