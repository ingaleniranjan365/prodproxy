"""Staging data: a non-production database or a data pipeline's tables, read-only, sampled through the privacy layer.

Production signals say what happened; they rarely say what the data looks like. Business logic often turns on it (which
orders have no customer, what a pipeline does with a currency it hasn't seen), and a few real-shaped rows from staging,
next to production's signals, are often what explains a bug. So prodproxy asks for staging explicitly, and reads it
with the same care as production:

  staging:
    databases:
      - name: orders-staging
        engine: postgres            # postgres or sqlite
        dsn_env: STAGING_ORDERS_DSN # the read-only login's DSN, in an environment variable (never in the file)
        tables: [orders, order_events]   # optional: only these tables may be read
        row_limit: 200              # most rows any one read returns (default 100)
        synthetic: false            # true when staging holds only made-up data: no privacy pass, no review
    pipelines:
      - name: nightly-orders-etl
        kind: airflow               # or dbt, spark, a cron script: what moves the data
        reads: [orders]             # its inputs, as tables in a staging database above
        writes: [orders_daily]
        notes: "converts amounts to EUR at the day's first rate"

Every read is one SELECT (or WITH ... SELECT), in a read-only transaction with a statement timeout, capped at the row
limit. The login is proven read-only first (a write must fail). Unless the database is marked synthetic, rows pass
through the privacy layer like any production signal: staging databases are often copies of production.
"""
from __future__ import annotations

import os
import re
import sqlite3

from .sources.db import NotReadOnly

# one statement: SELECT or WITH ... SELECT; no statement separators, no data-changing keywords anywhere
_SELECT = re.compile(r"^\s*(select|with)\b", re.I | re.S)
_FORBIDDEN = re.compile(r"\b(insert|update|delete|merge|truncate|drop|alter|create|grant|revoke|copy|call|vacuum|"
                        r"lock|refresh|cluster|reindex|execute|prepare|listen|notify|into)\b", re.I)


def check_sql(sql: str) -> str:
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        raise ValueError("one statement only")
    if not _SELECT.match(s):
        raise ValueError("only SELECT (or WITH ... SELECT) may be run against staging")
    scrubbed = re.sub(r"'(?:[^']|'')*'", "''", s)  # string literals may contain any word
    if _FORBIDDEN.search(scrubbed):
        raise ValueError(f"not a read: {_FORBIDDEN.search(scrubbed).group(0)!r} is not allowed")
    return s


def _db(cfg: dict, name: str) -> dict:
    for d in (cfg.get("staging") or {}).get("databases") or []:
        if d.get("name") == name:
            return d
    names = [d.get("name") for d in (cfg.get("staging") or {}).get("databases") or []]
    raise KeyError(f"no staging database named {name!r} in the answers file (have: {names or 'none'})")


def _tables_used(sql: str) -> set[str]:
    return {m.group(1).split(".")[-1].strip('"').lower()
            for m in re.finditer(r"\b(?:from|join)\s+([\w.\"]+)", re.sub(r"'(?:[^']|'')*'", "''", sql), re.I)}


def describe(answers: dict) -> dict:
    """What staging the answers file names: databases (without secrets) and pipelines."""
    st = answers.get("staging") or {}
    return {"databases": [{k: d.get(k) for k in ("name", "engine", "tables", "row_limit", "synthetic", "dsn_env", "path")}
                          for d in st.get("databases") or []],
            "pipelines": st.get("pipelines") or []}


def read(answers: dict, database: str, sql: str = "", table: str = "", limit: int = 50) -> dict:
    """Rows from a staging database: a table's newest rows, or one SELECT. Read-only, capped, privacy applied by the caller."""
    d = _db(answers, database)
    cap = int(d.get("row_limit", 100))
    n = max(1, min(int(limit or 50), cap))
    if table and not sql:
        if not re.fullmatch(r"[\w.]+", table):
            raise ValueError("table must be a plain name")
        sql = f"select * from {table}"
    sql = check_sql(sql)
    allowed = {t.split(".")[-1].lower() for t in d.get("tables") or []}
    if allowed and not _tables_used(sql) <= allowed:
        raise ValueError(f"only these tables may be read: {sorted(allowed)}")
    wrapped = f"select * from ({sql}) as q limit {n}"
    engine = d.get("engine", "postgres")
    if engine == "sqlite":
        con = sqlite3.connect(f"file:{d['path']}?mode=ro", uri=True)
        try:
            try:
                con.execute("create table __prodproxy_probe (x)")
                raise NotReadOnly("a write succeeded; refusing to use this staging database")
            except sqlite3.OperationalError as e:
                if "readonly" not in str(e).lower():
                    raise
            cur = con.execute(wrapped)
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            con.close()
    elif engine == "postgres":
        import psycopg  # optional extra: pip install 'prodproxy[postgres]'
        with psycopg.connect(os.environ[d["dsn_env"]]) as con:
            con.read_only = True
            cur = con.cursor()
            cur.execute("set statement_timeout = '5s'")
            cur.execute("""select count(*) from information_schema.role_table_grants
                           where grantee = current_user and privilege_type in ('INSERT','UPDATE','DELETE','TRUNCATE')""")
            if cur.fetchone()[0]:
                raise NotReadOnly("this staging login can write; ask for a read-only role")
            cur.execute(wrapped)
            cols = [c.name for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    else:
        raise ValueError(f"staging engine {engine!r} is not supported yet (postgres, sqlite)")
    rows = [{k: (v if isinstance(v, (int, float, str, bool)) or v is None else str(v)) for k, v in r.items()} for r in rows]
    return {"database": database, "sql": sql, "rows": rows, "returned": len(rows), "limit": n,
            "synthetic_source": bool(d.get("synthetic"))}
