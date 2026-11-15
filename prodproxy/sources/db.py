"""DB: a non-prod, read-only login. prodproxy proves it is read-only before using it, then learns the *shape*
of the data (tables, row counts, column types, null rates, ranges). It never copies row values."""
from __future__ import annotations

import os
import sqlite3


class NotReadOnly(RuntimeError):
    pass


def sqlite_profile(path: str, sample_cap: int = 100_000) -> dict:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:  # prove read-only: a write must fail
        con.execute("create table __prodproxy_probe (x)")
        con.rollback()
        raise NotReadOnly("a write succeeded; refusing to use this connection")
    except sqlite3.OperationalError as e:
        if "readonly" not in str(e).lower():
            raise
    tables = {}
    for (t,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
        rows = con.execute(f'select count(*) from "{t}"').fetchone()[0]
        cols = {}
        for _, name, typ, *_ in con.execute(f'pragma table_info("{t}")'):
            nulls, distinct = con.execute(
                f'select sum("{name}" is null), count(distinct "{name}") from (select "{name}" from "{t}" limit {sample_cap})').fetchone()
            col = {"type": typ or "?", "null_rate": round((nulls or 0) / rows, 3) if rows else None, "distinct": distinct}
            if (typ or "").upper() in ("INTEGER", "REAL", "NUMERIC"):
                lo, hi, avg = con.execute(f'select min("{name}"), max("{name}"), avg("{name}") from "{t}"').fetchone()
                col.update({"min": lo, "max": hi, "mean": round(avg, 2) if avg is not None else None})
            cols[name] = col
        tables[t] = {"rows": rows, "columns": cols}
    con.close()
    return {"engine": "sqlite", "read_only_verified": True, "tables": tables}


def postgres_profile(dsn_env: str) -> dict:
    import psycopg  # optional extra: pip install 'prodproxy[postgres]'
    with psycopg.connect(os.environ[dsn_env]) as con:
        con.read_only = True
        cur = con.cursor()
        cur.execute("""select count(*) from information_schema.role_table_grants
                       where grantee = current_user and privilege_type in ('INSERT','UPDATE','DELETE','TRUNCATE')""")
        if cur.fetchone()[0]:
            raise NotReadOnly("this login can write; ask for a read-only role")
        cur.execute("""select table_schema, table_name, column_name, data_type from information_schema.columns
                       where table_schema not in ('pg_catalog','information_schema') order by 1,2""")
        tables: dict = {}
        for schema, table, col, typ in cur.fetchall():
            tables.setdefault(f"{schema}.{table}", {"columns": {}})["columns"][col] = {"type": typ}
        cur.execute("select schemaname||'.'||relname, n_live_tup from pg_stat_user_tables")
        for name, n in cur.fetchall():
            tables.setdefault(name, {"columns": {}})["rows"] = n
        cur.execute("select schemaname||'.'||tablename, attname, null_frac, n_distinct from pg_stats")
        for name, col, nf, nd in cur.fetchall():
            if name in tables and col in tables[name]["columns"]:
                tables[name]["columns"][col].update({"null_rate": round(nf, 3), "distinct_estimate": nd})
    return {"engine": "postgres", "read_only_verified": True, "tables": tables}
