"""The interview: what signals exist, and how may prodproxy read them? Answers come from the terminal, or from
an answers file so the same interview can be replayed (and checked into a repo, minus secrets)."""
from __future__ import annotations

import sys

import yaml

QUESTIONS = [
    ("service", "name", "What's the service called?", None),
    ("service", "repo", "Path to its repo on this machine?", None),
    ("service", "start", "Command to start it locally (use {port})? Leave blank if you don't know.", ""),
    ("logs", "mode", "Logs: 'file', 'openobserve-api', 'openobserve-links' (you share example links), or 'none'?", "file"),
    ("metrics", "mode", "Metrics: 'scrape' (/metrics), 'prometheus' (API/Promxy), 'manual' (you run queries I give you), or 'none'?", "scrape"),
    ("db", "mode", "DB: 'sqlite' (path), 'postgres' (DSN in an env var), or 'none'? Non-prod and read-only only.", "none"),
    ("approval", "policy", "Approvals: 'ask' every time, or 'read-only' (pre-approve read-only reads)?", "ask"),
]


def load_answers(path: str | None) -> dict:
    if path:
        return yaml.safe_load(open(path))
    if not sys.stdin.isatty():
        raise SystemExit("no terminal: pass --answers answers.yaml")
    a: dict = {}
    for section, key, q, default in QUESTIONS:
        v = input(f"{q} " + (f"[{default}] " if default else "")).strip() or default
        a.setdefault(section, {})[key] = v
    return a
