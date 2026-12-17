"""Everything prodproxy learns goes into one SQLite file, so later steps (and later runs) build on it."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
create table if not exists answers   (section text, key text, value text, primary key (section, key));
create table if not exists sources   (kind text primary key, mode text, config text, status text, updated text);
create table if not exists approvals (id integer primary key, ts text, kind text, action text, target text, decision text, how text);
create table if not exists findings  (id integer primary key, ts text, kind text, key text, value text);
create table if not exists runs      (id integer primary key, ts text, attempt integer, outcome text, detail text);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # MCP tool calls run on worker threads, one at a time per session, so the connection is shared across threads
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)

    def answer(self, section: str, key: str, value) -> None:
        self.db.execute("insert or replace into answers values (?,?,?)", (section, key, json.dumps(value)))
        self.db.commit()

    def source(self, kind: str, mode: str, config: dict, status: str) -> None:
        """Never store secrets here: config holds env var *names*, not their values."""
        self.db.execute("insert or replace into sources values (?,?,?,?,?)", (kind, mode, json.dumps(config), status, now()))
        self.db.commit()

    def approval(self, kind: str, action: str, target: str, decision: str, how: str) -> None:
        self.db.execute("insert into approvals (ts, kind, action, target, decision, how) values (?,?,?,?,?,?)",
                        (now(), kind, action, target, decision, how))
        self.db.commit()

    def finding(self, kind: str, key: str, value) -> None:
        self.db.execute("insert into findings (ts, kind, key, value) values (?,?,?,?)", (now(), kind, key, json.dumps(value)))
        self.db.commit()

    def run(self, attempt: int, outcome: str, detail) -> None:
        self.db.execute("insert into runs (ts, attempt, outcome, detail) values (?,?,?,?)", (now(), attempt, outcome, json.dumps(detail)))
        self.db.commit()

    def latest(self, kind: str) -> dict:
        rows = self.db.execute("select key, value from findings where kind=? order by id", (kind,)).fetchall()
        return {k: json.loads(v) for k, v in rows}

    def rows(self, sql: str, *args) -> list[tuple]:
        return self.db.execute(sql, args).fetchall()
