"""Traces: is any tracing already set up, and could we get more signal out of it?"""
from __future__ import annotations

import os
import re
import socket
from pathlib import Path

HINTS = {
    "opentelemetry": re.compile(r"opentelemetry", re.I),
    "otel env": re.compile(r"OTEL_[A-Z_]+"),
    "java agent": re.compile(r"-javaagent:"),
    "jaeger": re.compile(r"jaeger", re.I),
    "zipkin": re.compile(r"zipkin", re.I),
    "datadog": re.compile(r"ddtrace|dd-trace", re.I),
}
PORTS = {4317: "OTLP gRPC", 4318: "OTLP HTTP", 16686: "Jaeger UI", 9411: "Zipkin"}
CODE = {".py", ".java", ".scala", ".kt", ".go", ".ts", ".js", ".properties", ".gradle"}
BUILD = {"pyproject.toml", "requirements.txt", "pom.xml", "build.gradle", "build.sbt", "package.json", "Dockerfile", ".env", "Procfile"}
SKIP = {".git", ".venv", "node_modules", "__pycache__", "models", "bin", ".cache", "data", "logs", "evals", "profile", "experiments"}


def _open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def detect(repo: Path, language_hint: str = "") -> dict:
    found: dict[str, list[str]] = {}
    for p in repo.rglob("*"):
        if any(part in SKIP for part in p.parts) or not p.is_file() or p.stat().st_size > 400_000:
            continue
        # code and build/deploy config only: docs and data files mention tracing without using it
        deployish = p.suffix in {".yaml", ".yml"} and any(w in p.name.lower() for w in ("compose", "deploy", "k8s", "helm", "values", "otel", "collector"))
        if not (p.suffix in CODE or p.name in BUILD or deployish):
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for name, rx in HINTS.items():
            if rx.search(text):
                found.setdefault(name, []).append(str(p.relative_to(repo)))
    env = sorted(k for k in os.environ if k.startswith("OTEL_"))
    ports = {f"{port} ({what})": _open(port) for port, what in PORTS.items()}
    has = bool(found) or bool(env) or any(ports.values())
    lang = language_hint or ("python" if any(repo.glob("*.toml")) or any(repo.glob("*.py")) else "java" if any(repo.glob("pom.xml")) else "")
    advice = {
        "python": "pip install opentelemetry-distro opentelemetry-exporter-otlp && opentelemetry-bootstrap -a install, then run under `opentelemetry-instrument`",
        "java": "attach the OpenTelemetry Java agent: -javaagent:opentelemetry-javaagent.jar (no code changes)",
    }.get(lang, "add OpenTelemetry auto-instrumentation for your language")
    return {"tracing_found": has, "code_hints": {k: v[:5] for k, v in found.items()}, "otel_env": env, "local_ports": ports,
            "recommendation": None if has else f"No tracing yet. Cheapest win: {advice}. Point it at an OTLP collector (e.g. OpenObserve accepts OTLP)."}
