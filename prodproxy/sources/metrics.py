"""Metrics: Prometheus (or Promxy) API if the user gives access; otherwise a /metrics scrape of the service,
or a list of PromQL queries the user approves and runs themselves (manual mode)."""
from __future__ import annotations

import os
import re

import httpx

LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([0-9.eE+-]+|NaN|\+Inf|-Inf)$')


def scrape(url: str, prefix: str | None = None) -> dict[str, float]:
    """Read a Prometheus exposition endpoint directly."""
    r = httpx.get(url, timeout=10)
    r.raise_for_status()
    out = {}
    for line in r.text.splitlines():
        m = LINE.match(line.strip())
        if m and (prefix is None or m.group(1).startswith(prefix)):
            out[m.group(1) + (m.group(2) or "")] = float(m.group(3))
    return out


def promql(base_url: str, query: str, token_env: str | None = None) -> list[dict]:
    headers = {"Authorization": f"Bearer {os.environ[token_env]}"} if token_env else {}
    r = httpx.get(f"{base_url.rstrip('/')}/api/v1/query", params={"query": query}, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()["data"]["result"]


def default_queries(service: str) -> list[str]:
    """What prodproxy asks for when it can't query Prometheus itself: the user approves and pastes results."""
    return [
        f'sum(rate(http_requests_total{{service="{service}"}}[5m])) by (path)',
        f'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{{service="{service}"}}[5m])) by (le))',
        f'sum(rate(http_requests_total{{service="{service}",status=~"5.."}}[5m]))',
        f'max_over_time(process_resident_memory_bytes{{service="{service}"}}[1h])',
        f'sum(kube_pod_container_status_restarts_total{{container="{service}"}})',
    ]


def summarise_histogram(samples: dict[str, float], name: str) -> dict:
    """p50/p95 estimate from a scraped histogram (bucket upper bounds)."""
    buckets = sorted(((float(re.search(r'le="([^"]+)"', k).group(1).replace("+Inf", "inf")), v)
                      for k, v in samples.items() if k.startswith(name + "_bucket")), key=lambda x: x[0])
    total = samples.get(name + "_count", 0)
    if not buckets or not total:
        return {}
    def q(p):
        return next((le for le, c in buckets if c >= p * total), None)
    return {"count": total, "p50_le_s": q(.5), "p95_le_s": q(.95), "mean_s": round(samples.get(name + "_sum", 0) / total, 3)}
