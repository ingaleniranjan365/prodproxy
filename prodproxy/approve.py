"""The approval gate. prodproxy never reads a signal the user hasn't approved, and every decision is recorded."""
from __future__ import annotations

import sys

from .store import Store


class Gate:
    def __init__(self, store: Store, policy: str = "ask"):
        """policy: 'ask' (prompt every time), 'read-only' (pre-approved in the answers file for read-only actions), 'deny',
        'tool-call' (MCP: the developer approved the tool call in their IDE; read-only actions only)."""
        self.store, self.policy = store, policy

    def ok(self, kind: str, action: str, target: str, read_only: bool = True) -> bool:
        if self.policy == "deny":
            decision, how = "denied", "policy"
        elif self.policy == "read-only" and read_only:
            decision, how = "approved", "pre-approved in answers file (read-only)"
        elif self.policy == "tool-call" and read_only:
            decision, how = "approved", "approved by the developer's tool call (read-only)"
        elif not sys.stdin.isatty():
            decision, how = "denied", "no terminal to ask"
        else:
            print(f"\n[approve?] {kind}: {action}\n  -> {target}")
            decision = "approved" if input("  approve this read? [y/N] ").strip().lower() in ("y", "yes") else "denied"
            how = "asked"
        self.store.approval(kind, action, target, decision, how)
        return decision == "approved"
