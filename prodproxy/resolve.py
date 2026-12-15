"""Resolve placeholders in answers values, so an answers file survives container restarts.

    {podman_port:cart:7070}  -> 127.0.0.1:<host port podman mapped to cart's 7070>
    {docker_port:cart:7070}  -> the same, via docker

Compose stacks often publish ports on random host ports that change on every restart; hard-coding them breaks the
next run. Anything else in the string is left as is (including {port}, which the replica fills in later)."""
from __future__ import annotations

import re
import subprocess

PLACEHOLDER = re.compile(r"\{(podman|docker)_port:([A-Za-z0-9_.-]+):(\d+)\}")


class Unresolved(RuntimeError):
    pass


def host_port(runtime: str, container: str, port: str) -> str:
    try:
        out = subprocess.run([runtime, "port", container, port], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unresolved(f"{runtime} port {container} {port}: {e}") from e
    for line in out.stdout.splitlines():  # e.g. 0.0.0.0:39169 or [::]:39169
        hp = line.strip().rsplit(":", 1)[-1]
        if hp.isdigit():
            return f"127.0.0.1:{hp}"
    raise Unresolved(f"{runtime} port {container} {port}: no published port ({out.stderr.strip() or 'is the container running?'})")


def resolve(value):
    """Resolve placeholders in a string, or recursively in a dict or list."""
    if isinstance(value, dict):
        return {k: resolve(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v) for v in value]
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda m: host_port(m.group(1), m.group(2), m.group(3)), value)
    return value
