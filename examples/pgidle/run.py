"""node-postgres #2112 ("Connection terminated unexpectedly" after idle), reproduced and its fix proven with prodproxy.

Three parts, run in order on one machine with PostgreSQL on 127.0.0.1:5432 (trust auth) and Node.js:
  1. production: the accounts API on the published pg 8.16.3, behind a TCP proxy that forgets connections idle for
     more than IDLE_S seconds, as a cloud load balancer does (scaled down from AWS NLB's 350 s). Bursty traffic for
     PROD_S seconds writes production's request log and the API's log.
  2. prodproxy: the loop a coding agent runs, through prodproxy's own MCP tool functions, with the node-postgres
     checkout as the project: read production, start a replica built on the checkout's pg-pool, replay production's
     traffic through a fault proxy with the same idle timeout (before), apply the fix, rebuild, replay (after),
     compare, record the fix (memory accepts it only if the replays prove it).
  3. the results are written to OUT (CONTEXT.md, the replays, the session log).

  python3 examples/pgidle/run.py <node-postgres checkout> <fix.diff> <out dir>
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PP = HERE.parent.parent
sys.path.insert(0, str(PP))
IDLE_S = float(os.environ.get("IDLE_S", "5"))
PROD_S = int(os.environ.get("PROD_S", "150"))
REPLAY_S = int(os.environ.get("REPLAY_S", "90"))
PSQL = os.environ.get("PSQL", "/usr/lib/postgresql/16/bin/psql -h 127.0.0.1 -U postgres")


def sh(cmd: str, **kw) -> str:
    return subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True, **kw).stdout


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def demo_config(app: Path) -> None:
    """This example's app settings: idle connections kept 60 s (the network forgets them after IDLE_S), and the app
    asks pg-pool to check long-idle clients (validateIdleAfterMillis). pg-pool versions without the option ignore it.
    The blind trial (experiment.sh) uses the service as it is, with neither."""
    f = app / "server.js"
    f.write_text(f.read_text().replace("  idleTimeoutMillis: 300000,\n",
                                       "  idleTimeoutMillis: 60000,\n  validateIdleAfterMillis: 1000,\n"))


def setup_db() -> None:
    if "accounts" not in sh(f"{PSQL} -d postgres -tAc 'select datname from pg_database'"):
        sh(f"{PSQL} -d postgres -c 'create database accounts'")
    sh(f"""{PSQL} -d accounts -c "drop table if exists accounts; create table accounts (id int primary key, balance int);
        insert into accounts select g, (random()*10000)::int from generate_series(1, 1000) g;" """)


def production(sig: Path) -> None:
    from prodproxy.faultproxy import FaultProxy
    sig.mkdir(parents=True, exist_ok=True)
    app = sig / "app"
    shutil.copytree(HERE / "service", app, dirs_exist_ok=True)
    demo_config(app)
    sh("npm ci --silent --no-audit --no-fund", cwd=app)  # production runs the published pg
    lb = FaultProxy("load balancer", "127.0.0.1", 5547, "127.0.0.1:5432", idle_timeout_s=IDLE_S)
    env = {**os.environ, "PORT": "8071", "PGPORT": "5547", "PGDATABASE": "accounts"}
    srv = subprocess.Popen(["node", "server.js"], cwd=app, env=env, stdout=open(sig / "server.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(1.5)
    wl = subprocess.Popen([sys.executable, str(HERE / "workload.py"), "production"],
                          env={**os.environ, "REQUEST_LOG": str(sig / "requests.jsonl"), "ACCOUNTS_ADDR": "127.0.0.1:8071"})
    log(f"production: {PROD_S}s of bursty traffic; the load balancer resets connections idle over {IDLE_S:g}s")
    time.sleep(PROD_S)
    wl.terminate()
    time.sleep(2)
    srv.terminate()
    lb.stop()
    rows = [json.loads(l) for l in (sig / "requests.jsonl").read_text().splitlines()]
    bad = [r for r in rows if r["status"] != 200]
    log(f"production: {len(rows)} requests, {len(bad)} failed ({len(bad) / max(1, len(rows)):.1%}); load balancer resets: {lb.idle_resets}")


def answers(repo: Path, sig: Path, out: Path) -> Path:
    replica = out / "replica-app"
    shutil.copytree(HERE / "service", replica, dirs_exist_ok=True)
    demo_config(replica)
    a = repo / ".prodproxy"
    a.mkdir(exist_ok=True)
    (a / "answers.yaml").write_text(f"""# node-postgres, exercised by an app that uses its pool, for issue #2112
service:
  name: accounts-api
  repo: {repo}
  start: "node server.js (HTTP on 8072; PostgreSQL database accounts)"
  health: "HTTP GET /health"
  dependencies:
    - "PostgreSQL, reached through a TCP load balancer that drops connections idle for more than {IDLE_S:g} s (the team's network settings)"
  deployment: "one instance; the pool keeps up to 5 connections, idle ones for 60 s"

logs:
  mode: file
  path: {sig}/requests.jsonl

app_logs:
  mode: file
  path: {sig}/server.log
  service: accounts-api

approval:
  policy: read-only

replica:
  cwd: {replica}
  build: "npm ci --silent --no-audit --no-fund && npm install --no-save --silent {repo}/packages/pg-pool"
  start: "node server.js"
  env:
    PORT: "8072"
    PGPORT: "5546"
    PGDATABASE: "accounts"
  port: 8072
  health: /health
  health_timeout_s: 60
  faults:
    - dependency: postgres
      listen_host: 127.0.0.1
      listen_port: 5546
      upstream: 127.0.0.1:5432
      idle_timeout_s: {IDLE_S:g}
      schedule: none

load:
  script: "python3 {HERE}/workload.py replay"
  env:
    REQUEST_LOG: "{sig}/requests.jsonl"
  concurrency: 5
""")
    return a / "answers.yaml"


async def loop(repo: Path, fix: Path, ans: Path, out: Path) -> dict:
    os.environ["PRODPROXY_PLAIN_FIRST"] = "off"
    os.environ["PRODPROXY_KNOWLEDGE_DIR"] = str(out / "knowledge")
    from prodproxy import mcp_server as m
    kw = {"answers_path": str(ans), "out_dir": str(out / "session")}
    steps = {}

    async def call(name, *a, **k):
        r = await getattr(m, name)(*a, **{**kw, **k})
        steps.setdefault(name, []).append(r)
        (out / "steps.jsonl").open("a").write(json.dumps({"tool": name, "args": [*a], "kwargs": k, "result": r}) + "\n")
        return r

    await call("start_task", "Users get 'Connection terminated unexpectedly' errors from the accounts API after quiet "
               "periods; most requests are fine. Issue brianc/node-postgres#2112.")
    log("prodproxy: production signals")
    await call("collect_production_signals")
    log("prodproxy: replica on the unfixed pg-pool, then the 'before' replay")
    r = json.loads(await call("start_replica"))
    assert r["healthy"], r
    before = json.loads(await call("replay_load", "before", REPLAY_S))
    before = before.get("result", before)
    log(f"before: {before.get('requests')} requests, error rate {before.get('error_rate')}")
    sh(f"git -C {repo} apply {fix}")
    log("prodproxy: fix applied; rebuild and the 'after' replay")
    r = json.loads(await call("start_replica"))
    assert r["healthy"], r
    after = json.loads(await call("replay_load", "after", REPLAY_S))
    after = after.get("result", after)
    log(f"after: {after.get('requests')} requests, error rate {after.get('error_rate')}")
    await call("compare_with_production")
    rec = json.loads(await call(
        "record_fix", "Dead idle clients handed out after a network idle timeout",
        "The pool hands out idle clients without checking them. A load balancer or NAT that forgets idle connections "
        "(or a frozen process) leaves them dead, and the first query on each fails with 'Connection terminated unexpectedly'.",
        "pg-pool checks a client that sat idle longer than validateIdleAfterMillis with SELECT 1 before handing it out; "
        "if the check fails, it discards the client and serves the caller from another or a new one.",
        reproduce=f"replay production's bursts and gaps through a fault proxy with idle_timeout_s {IDLE_S:g}",
        kind="configuration and pools", files=["packages/pg-pool/index.js"],
        lessons=["Errors cluster at the start of each burst after a gap longer than the network's idle timeout"]))
    await call("read_context")
    await m.stop_replica(**kw)
    return {"before": before, "after": after, "record": rec}


def main() -> None:
    repo, fix, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
    if subprocess.run(["git", "-C", str(repo), "diff", "--quiet", "--", "packages/pg-pool/index.js"]).returncode:
        sys.exit(f"{repo}: packages/pg-pool/index.js has changes; the 'before' replay needs the unfixed code")
    out.mkdir(parents=True, exist_ok=True)
    setup_db()
    sig = out / "production"
    production(sig)
    ans = answers(repo, sig, out)
    res = asyncio.run(loop(repo, fix, ans, out))
    shutil.copy(out / "session" / "CONTEXT.md", out / "CONTEXT.md") if (out / "session" / "CONTEXT.md").exists() else None
    (out / "summary.json").write_text(json.dumps(res, indent=1))
    log(f"done: {json.dumps({k: (v.get('error_rate') if isinstance(v, dict) else v) for k, v in res.items() if k != 'record'})}; "
        f"memory: {res['record'].get('outcome') or res['record'].get('quarantined')}")


if __name__ == "__main__":
    main()
