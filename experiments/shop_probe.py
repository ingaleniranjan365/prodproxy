"""Check what this machine has for running the Astronomy Shop: podman, its machine's memory, cached shop images, the
shop checkout and free disk. Writes RESULTS.md to --out. Run through suite/research.sh as SCENARIO=prodproxy.shop_probe."""
import argparse
import shutil
import subprocess
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)


def sh(cmd: str) -> str:
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120)
    return (r.stdout + r.stderr).strip()


demo = Path.home() / "portfolio" / "opentelemetry-demo"
lines = ["# Shop probe", ""]
for title, cmd in [
    ("podman", "command -v podman && podman --version"),
    ("podman machines", "podman machine list 2>&1"),
    ("podman info (memory, cpus)", "podman info --format '{{.Host.MemTotal}} {{.Host.CPUs}}' 2>&1"),
    ("running containers", "podman ps --format '{{.Names}} {{.Status}}' 2>&1 | head -60"),
    ("shop images", "podman images --format '{{.Repository}}:{{.Tag}} {{.Size}}' 2>&1 | grep -i -E 'opentelemetry|otel|demo|envoy|postgres|valkey|jaeger|prometheus|grafana|opensearch|flagd|kafka' | head -80"),
    ("podman compose", "podman compose version 2>&1 | head -3"),
    ("disk", "df -h $HOME | tail -1"),
    ("host memory", "sysctl -n hw.memsize 2>&1; vm_stat 2>&1 | head -5"),
    ("demo checkout", f"git -C {demo} log --oneline -1 2>&1; git -C {demo} branch 2>&1 | head; git -C {demo} status --short 2>&1 | head"),
    ("demo services", f"ls {demo}/src 2>&1 | tr '\\n' ' '"),
    ("compose memory limits", f"grep -n -E '^  [a-z-]+:$|memory:' {demo}/docker-compose.yml 2>/dev/null | head -120 || grep -n -E '^  [a-z-]+:$|memory:' {demo}/compose.yaml | head -120"),
    ("go, java", "command -v go; command -v java"),
]:
    lines += [f"## {title}", "", "```", sh(cmd), "```", ""]
(out / "RESULTS.md").write_text("\n".join(lines))
print("probe written")
