"""prodproxy run --answers answers.yaml

interview -> approved reads of logs, metrics, DB, traces -> SQLite -> replica + production-shaped load -> CONTEXT.md
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import context, faultproxy
from .approve import Gate
from .interview import load_answers
from .replica import Replica, run_load, run_script_load
from .resolve import resolve
from . import loadgen
from .sources import db as dbsrc
from .sources import jaeger as jsrc
from .sources import logs as logsrc
from .sources import metrics as msrc
from .sources import opensearch as ossrc
from .sources import traces as tsrc
from .store import Store


def collect(a: dict, store: Store, gate: Gate, priv=None) -> None:
    """Read every production signal the answers file names. With a privacy layer (priv), each source's findings pass
    through it before they are stored: personal and secret values become synthetic stand-ins (see privacy.py)."""
    from .privacy import is_synthetic, sink
    raw = store
    for section, values in a.items():
        if isinstance(values, dict):
            for k, v in values.items():
                if not k.startswith("_"):  # private keys (e.g. a test's fake transport) are not answers
                    store.answer(section, k, v)

    # --- logs (most important) ---
    L = a.get("logs", {})
    store = sink(raw, priv, L)
    if L.get("links"):
        tpl = logsrc.learn_openobserve(L["links"])
        end = datetime.now(timezone.utc)
        example = logsrc.openobserve_link(tpl, f"SELECT * FROM \"{tpl['stream']}\" WHERE level = 'error'", end - timedelta(hours=1), end)
        store.finding("logs", "openobserve_template", tpl)
        store.finding("logs", "openobserve_example_link", example)
        store.source("logs", "openobserve-links", {"base": tpl["base"], "org": tpl["org"], "stream": tpl["stream"]}, "pattern learned")
    if L.get("mode") == "file" and gate.ok("logs", "read log file", L["path"]):
        events = logsrc.read_jsonl(Path(L["path"]))
        store.finding("logs", "traffic_shape", logsrc.traffic_shape(events, size_key=L.get("size_field"),
                                                                    latency_key=L.get("latency_field")))
        store.source("logs", "file", {"path": L["path"]}, f"{len(events)} events read")
    elif L.get("mode") == "stated":  # no observability, or not shared: the developer's own description of production
        store.finding("logs", "traffic_shape", logsrc.stated_shape(L))
        store.source("logs", "stated", {"facts": sorted(k for k in L if k != "mode")}, "stated by the developer, not measured")
    elif L.get("mode") == "openobserve-api" and gate.ok("logs", "search OpenObserve", L["base_url"]):
        end = datetime.now(timezone.utc)
        hits = logsrc.openobserve_search(L["base_url"], L["org"], L["sql"], end - timedelta(hours=L.get("hours", 24)), end, L["token_env"])
        store.finding("logs", "traffic_shape", logsrc.traffic_shape(hits))
        store.source("logs", "openobserve-api", {"base_url": L["base_url"], "token_env": L["token_env"]}, f"{len(hits)} hits")

    AL = a.get("app_logs", {})
    store = raw  # the developer's own words, not production data
    if AL.get("mode") == "stated":  # what the developer has seen in the logs, in their words
        store.finding("logs", "app_logs", {"source": "stated by the developer, not measured", "stated": True,
                                           "notes": AL.get("notes") or []})
        store.source("app_logs", "stated", {"notes": len(AL.get("notes") or [])}, "stated by the developer")

    # --- production traces (when there are no request logs: the traffic shape comes from Jaeger) ---
    P = a.get("production_traces", {})
    store = sink(raw, priv, P)
    if P.get("mode") == "jaeger" and gate.ok("traces", f"query Jaeger for {P['service']} {P.get('operation') or ''}", P["base_url"]):
        traces = jsrc.fetch(resolve(P["base_url"]), P["service"], P.get("operation"), P.get("lookback", "1h"), int(P.get("limit", 200)))
        shape = jsrc.traffic_shape(traces, P["service"], P.get("operation"))
        store.finding("logs", "traffic_shape", shape)
        store.finding("traces", "production_downstream_ms", shape.get("downstream_ms", {}))
        store.source("traces", "jaeger", {"base_url": P["base_url"], "service": P["service"]}, f"{len(traces)} traces, {shape['events']} requests")
        # every client call the service made in the window, whatever the root (background jobs too): how each dependency behaved
        if P.get("incidents", True) and gate.ok("traces", f"query Jaeger for all of {P['service']}'s downstream calls", P["base_url"]):
            lb, lim = P.get("incident_lookback", P.get("lookback", "1h")), int(P.get("incident_limit", 1000))
            all_traces = []
            try:
                all_traces = jsrc.fetch(resolve(P["base_url"]), P["service"], None, lb, lim)
            except Exception as e:  # a struggling Jaeger must not stop the other signals; the fault queries below may still work
                store.source("traces", "jaeger-all-calls", {"service": P["service"]}, f"error: {type(e).__name__}: {str(e)[:160]}")
            # the dependencies the replica will replay faults for: query their client operation directly, so an incident
            # further back than the newest `incident_limit` traces is still found
            for f in a.get("replica", {}).get("faults", []) or []:
                if f.get("client_operation"):
                    try:
                        all_traces += jsrc.fetch(resolve(P["base_url"]), P["service"], f["client_operation"], lb, lim)
                    except Exception as e:
                        store.source("traces", f"jaeger-{f['client_operation']}", {"service": P["service"]}, f"error: {type(e).__name__}")
            prof = jsrc.dependency_profile(all_traces, P["service"], int(P.get("bucket_s", 30)))
            store.finding("traces", "dependency_incidents", prof)
            store.source("traces", "jaeger-dependencies", {"service": P["service"]},
                         f"{len(all_traces)} traces, {sum(len(v['incidents']) for v in prof.values())} dependency incidents")

    # --- application logs (OpenSearch, through a read-only role proven before any read) ---
    store = sink(raw, priv, L)
    if L.get("mode") == "opensearch":
        cfg = {**L, "base_url": resolve(L["base_url"])}
        what = f"search {cfg.get('index', 'otel-logs-*')} for {cfg['service']}'s logs, read-only role (proven before reading)"
        if gate.ok("logs", what, cfg["base_url"]):
            incs = incidents(store.latest("traces").get("dependency_incidents") or {})
            safe_cfg = {k: cfg.get(k) for k in ("base_url", "index", "service", "user_env", "password_env", "api_key_env")}
            try:
                summ = ossrc.summary(cfg, incs)
                store.finding("logs", "app_logs", summ)
                store.source("logs", "opensearch", safe_cfg,
                             f"{summ['total_lines']} lines, {len(incs)} incident windows; read-only verified as {summ['signed_in_as'].get('user')}")
            except (ossrc.NotReadOnly, ossrc.Unsecured) as e:
                store.finding("logs", "app_logs", {"refused": str(e)})
                store.source("logs", "opensearch", safe_cfg, f"refused: {e}")
            except KeyError as e:  # the answers file names an environment variable that isn't set
                store.finding("logs", "app_logs", {"refused": f"environment variable {e} is not set (the read-only login's credentials)"})
                store.source("logs", "opensearch", safe_cfg, f"not read: {e} not set")
            except Exception as e:  # unreachable, bad index, TLS: record it and carry on with the other signals
                store.finding("logs", "app_logs", {"refused": f"could not read logs: {type(e).__name__}: {str(e)[:200]}"})
                store.source("logs", "opensearch", safe_cfg, f"error: {type(e).__name__}")

    # --- application logs from a text file (services that log to stdout), with process restarts as incidents ---
    A = a.get("app_logs", {})
    store = sink(raw, priv, A)
    if A.get("mode") == "file" and gate.ok("logs", "read the application log file", A["path"]):
        from .sources import textlogs
        try:
            incs = textlogs.restarts(Path(A["events"])) if A.get("events") else []
            summ = textlogs.summary(A, incs)
            store.finding("logs", "app_logs", summ)
            if incs:
                store.finding("logs", "process_restarts", incs[-20:])
            store.source("logs", "file", {"path": A["path"]}, f"{summ['total_lines']} lines, {len(incs)} restarts")
        except OSError as e:
            store.finding("logs", "app_logs", {"refused": f"could not read {A['path']}: {e}"})

    # --- a dependency's own event log (a managed service's maintenance, failovers, endpoint changes) ---
    found = []
    for D in a.get("dependency_events") or []:
        if D.get("mode", "file") == "file" and gate.ok("logs", f"read {D.get('dependency', 'a dependency')}'s event log", D["path"]):
            from .sources import depevents
            try:
                summ = depevents.summary(D)
                found.append(summ if priv is None or priv.mode == "off" or is_synthetic(D)
                             else priv.walk(summ, f"dependency_events.{D.get('dependency', 'dependency')}"))
            except OSError as e:
                found.append({"dependency": D.get("dependency"), "refused": f"could not read {D['path']}: {e}"})
    store = raw
    if found:
        store.finding("logs", "dependency_events", found)
        store.source("logs", "dependency events", {"paths": [D["path"] for D in a.get("dependency_events") or []]},
                     ", ".join(f"{f.get('dependency')}: {f.get('total', 0)} events" for f in found))

    M = a.get("metrics", {})
    store = sink(raw, priv, M)
    if M.get("mode") == "scrape" and gate.ok("metrics", "scrape /metrics", M["url"]):
        samples = msrc.scrape(M["url"], M.get("prefix"))
        hl = {k: v for k, v in samples.items() if "_bucket" not in k and "_created" not in k}
        for h in M.get("histograms", []):
            hl[h] = msrc.summarise_histogram(samples, h)
        store.finding("metrics", "highlights", hl)
        store.source("metrics", "scrape", {"url": M["url"]}, f"{len(samples)} samples")
    elif M.get("mode") == "prometheus" and gate.ok("metrics", "run PromQL", M["base_url"]):
        store.finding("metrics", "highlights", {q: msrc.promql(resolve(M["base_url"]), q, M.get("token_env")) for q in M.get("queries", [])})
        store.source("metrics", "prometheus", {"base_url": M["base_url"]}, "queried")
    elif M.get("mode") == "manual":
        qs = msrc.default_queries(a["service"]["name"])
        store.finding("metrics", "requested_queries", qs)
        store.source("metrics", "manual", {"queries": len(qs)}, "waiting for user to run and paste results")

    # --- db (non-prod, read-only, verified) ---
    D = a.get("db", {})
    store = sink(raw, priv, D)
    if D.get("mode") == "sqlite" and gate.ok("db", "open read-only and profile shape", D["path"]):
        store.finding("db", "profile", dbsrc.sqlite_profile(D["path"]))
        store.source("db", "sqlite", {"path": D["path"]}, "read-only verified")
    elif D.get("mode") == "postgres" and gate.ok("db", "connect read-only and profile shape", f"DSN from ${D['dsn_env']}"):
        store.finding("db", "profile", dbsrc.postgres_profile(D["dsn_env"]))
        store.source("db", "postgres", {"dsn_env": D["dsn_env"]}, "read-only verified")

    # --- traces ---
    store = raw  # a scan of the repository and local ports, not production data
    if gate.ok("traces", "scan repo + local ports for tracing", a["service"]["repo"]):
        t = tsrc.detect(Path(a["service"]["repo"]))
        for k, v in t.items():
            store.finding("traces", k, v)
        store.source("traces", "detect", {}, "found" if t["tracing_found"] else "none found")
    if priv is not None:
        raw.finding("privacy", "ledger", priv.report())


def incidents(profile: dict) -> list[dict]:
    """Dependency incidents from the Jaeger profile, as [{dependency, mode, start, end}], for log windows."""
    return [{"dependency": op, "mode": i.get("mode"), "start": i["start"], "end": i["end"]}
            for op, p in (profile or {}).items() for i in p.get("incidents", [])]


def replica_log_summary(db: Path, since_ns: int = 0, until_ns: int | None = None, top: int = 10) -> dict:
    """What the replica logged in a window (a replay), as counts by level and templates."""
    import sqlite3
    from . import logtemplates as lt
    if not db.exists():
        return {}
    con = sqlite3.connect(db)
    try:
        rows = con.execute("select ts_ns, level, body, trace_id from logs where ts_ns >= ? and ts_ns < ?",
                           (since_ns, until_ns or 2**62)).fetchall()
    except sqlite3.OperationalError:  # a store from before logs were kept
        rows = []
    con.close()
    return lt.summarise([{"ts": t / 1e9, "level": lv, "body": b, "trace_id": tr} for t, lv, b, tr in rows], top=top)


def leads(store: Store) -> list[str]:
    shape, m, t, rep = store.latest("logs").get("traffic_shape", {}), store.latest("metrics"), store.latest("traces"), store.latest("replica")
    out = []
    lat = shape.get("latency_ms", {})
    if lat.get("p50") and lat.get("p95") and lat["p95"] > 2 * lat["p50"]:
        out.append(f"Tail latency: p95 {lat['p95']} ms is more than 2x p50 {lat['p50']} ms. Look for contention (pools, locks, queues).")
    for reason, n in (shape.get("degraded") or {}).items():
        out.append(f"{n} degraded responses in production with reason '{reason}'. Reproduce one in the replica first.")
    if shape.get("error_rate"):
        out.append(f"Error rate {shape['error_rate']}. Pull those requests' logs (generate a link, get it approved).")
    app = store.latest("logs").get("app_logs") or {}
    for w in app.get("around_incidents", []):
        for t in w.get("spiking_templates", [])[:3]:
            if t.get("still_elevated_after"):
                out.append(f"Log line still over-represented after the incident ended ({w['incident']}): [{t['level']}] {t['template']} "
                           f"({t['share_pct']['before']}% of lines before, {t['share_pct']['after']}% after). The service may not be recovering on its own.")
    for t in (app.get("errors_and_warnings") or {}).get("templates", [])[:2]:
        out.append(f"Most frequent {t['level'].lower()} in production logs: {t['template']} ({t['count']}x)")
    if not t.get("tracing_found"):
        out.append("No tracing: you can see that requests are slow, not why. " + (t.get("recommendation") or ""))
    load = rep.get("load_result", {})
    if load.get("latency_ms", {}).get("p50") and lat.get("p50") and load["latency_ms"]["p50"] > 1.5 * lat["p50"]:
        out.append("The replica is slower than production at the same request shape. Check shared dependencies and CPU on this laptop.")
    return out or ["Nothing stands out yet; collect more production history."]


def trace_summary(db: Path) -> dict:
    """Where the time goes, from the traces the replica produced."""
    import sqlite3
    if not db.exists():
        return {}
    con = sqlite3.connect(db)
    rows = con.execute("select service, name, count(*), avg(dur_ms), max(dur_ms) from spans group by 1, 2 order by avg(dur_ms) desc limit 12").fetchall()
    slowest = con.execute("select trace_id, dur_ms from spans where parent_id is null order by dur_ms desc limit 1").fetchone()
    roots = con.execute("select count(*) from spans where parent_id is null").fetchone()[0]
    con.close()
    return {"traces": roots, "slowest": {"trace_id": slowest[0], "dur_ms": round(slowest[1], 1)} if slowest else None, "spans_by_avg_ms": [{"service": s, "span": n, "count": c, "avg_ms": round(a, 1), "max_ms": round(m, 1)} for s, n, c, a, m in rows]}


def serve_traces(db: Path, port: int, load_defaults: dict | None, background: bool, bind: str | None = None):
    import threading
    import uvicorn
    from .tracestore import create_app
    import os
    host = bind or os.getenv("PRODPROXY_BIND", "127.0.0.1")
    server = uvicorn.Server(uvicorn.Config(create_app(db, load_defaults), host=host, port=port, log_level="warning"))
    if not background:
        server.run()
        return None
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    import time
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    return server


def load_defaults(answers: dict | None, target: str | None) -> dict:
    if not answers:
        return {"target": target} if target else {}
    L, R = answers.get("load", {}), answers.get("replica", {})
    return {"target": target or f"http://127.0.0.1:{R.get('port', 8080)}", "path": L.get("path", "/"), "field": L.get("field", "body"),
            "corpus": L.get("corpus", ""), "corpus_field": L.get("corpus_field", "text"), "concurrency": L.get("concurrency", 2)}


def replay(rep: Replica, answers: dict, store: Store, out: Path, duration_s: int, scale: float | None = None,
           priv=None) -> dict:
    """Production-shaped load against a running replica; records the result and the replica's trace summary.
    With a privacy layer, production files the load reads (load.env paths, load.corpus) are synthesized copies."""
    from .privacy import sanitize_load
    rspec, load = answers["replica"], sanitize_load(answers["load"], answers, priv, out)
    shape = store.latest("logs").get("traffic_shape", {})
    scale = float(load.get("scale", 1.0)) if scale is None else scale
    import time
    t0 = time.time_ns()
    faultproxy.begin_all(answers, store, duration_s)  # recorded dependency incidents replay on the load's clock
    if load.get("script"):
        res = run_script_load(rep.port, load, shape, scale, duration_s, rspec["cwd"])
    else:
        res = run_load(rep.port, load, shape, scale, duration_s)
    faultproxy.drain_events(store)
    store.finding("replica", "port", rep.port)
    store.finding("replica", "load_result", res)
    if rspec.get("tracing"):
        time.sleep(2.5)  # let the agent flush its last batch
        store.finding("traces", "summary", trace_summary(out / "traces.db"))
        logs = replica_log_summary(out / "traces.db", t0)
        if logs.get("lines"):
            res["logs"] = logs
            store.finding("replica", "load_result", res)
    return res


def main() -> None:
    if sys.argv[1:2] == ["preflight"]:  # `prodproxy preflight`: a job's setup on a cheap copy of its target, before the real run
        from .preflight import main as preflight_main
        sys.exit(preflight_main(sys.argv[2:]))
    if sys.argv[1:2] == ["mcp"]:  # `prodproxy mcp`: the MCP server, as MCP clients launch it from the registry (uvx prodproxy mcp)
        from .mcp_server import main as mcp_main
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        mcp_main()
        return
    ap = argparse.ArgumentParser(prog="prodproxy")
    ap.add_argument("command", choices=["run", "collect", "context", "traces", "load", "discover", "knowledge", "review",
                                        "secure"])
    ap.add_argument("args", nargs="*", help="knowledge: where | index | show NODE | recall TEXT | export PATH | import PATH")
    ap.add_argument("--project", default=".", help="discover: the repository to read")
    ap.add_argument("--service", default="", help="discover: the compose service to replicate")
    ap.add_argument("--answers")
    ap.add_argument("--out", default=".prodproxy")
    ap.add_argument("--duration", type=int, default=40, help="seconds of load")
    ap.add_argument("--port", type=int, default=4318, help="trace store port (OTLP/HTTP + UI)")
    ap.add_argument("--target", help="load target base URL")
    ap.add_argument("--profile", default="steady", choices=loadgen.PROFILES)
    ap.add_argument("--rps", type=float, default=0.5)
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--path", help="load: request path (default from answers, else /)")
    ap.add_argument("--field", help="load: JSON field the corpus text goes into")
    ap.add_argument("--corpus", help="load: YAML or JSON Lines file of inputs")
    ap.add_argument("--corpus-field", help="load: field of each corpus item to send (default text)")
    ap.add_argument("--replay", action="store_true", help="load: send whole corpus items as-is (real inputs)")
    ap.add_argument("--guard", default="", help="load: pause while this guard file says ok=false (stack/guard.py)")
    a = ap.parse_args()
    out = Path(a.out)

    if a.command == "discover":  # draft .prodproxy/answers.yaml from the repository, and list what only you can answer
        from .discover import write_draft
        r = write_draft(Path(a.project), a.service)
        print(f"wrote {r['answers_file']}\n\nOpen questions:")
        print("\n".join(f"- {q}" for q in r["questions"]))
        return

    if a.command == "review":  # the developer approves or drops each production source before the agent sees it
        from . import privacy as privmod, review as rev
        answers = load_answers(a.answers or str(Path(a.project) / ".prodproxy" / "answers.yaml"))
        pending = out / "pending" / "context.db"
        if not pending.exists():
            print(f"nothing waiting for review in {out} (the agent's collect call creates it)")
            return
        priv = privmod.for_project(answers, out)
        decisions = rev.ask_terminal(rev.disclosure(Store(pending), answers))
        rev.write_decision(out, priv.key, pending, decisions)
        print("recorded: " + ", ".join(f"{g} {'approved' if ok else 'dropped'}" for g, ok in decisions.items())
              + "\ntell the agent to continue; it gets only what you approved")
        return

    if a.command == "secure":  # Claude Code settings that keep the agent away from raw production data
        from . import secure
        project = Path(a.project).resolve()
        answers = load_answers(a.answers or str(project / ".prodproxy" / "answers.yaml"))
        path, settings = secure.write(answers, project, project / ".prodproxy")
        print(f"wrote {path}: {len(settings['permissions']['deny'])} deny rules, Bash sandbox on (no unsandboxed retries), "
              f"{len(settings['sandbox']['credentials']['envVars'])} credential variables hidden; network unchanged.\n"
              "The Bash sandbox is not a security boundary by itself: for untrusted code, run Claude Code in a container or VM too "
              "(docs/SECURITY.md).")
        return

    if a.command == "knowledge":  # prodproxy's memory of this project: on this machine, outside the repo
        from . import knowledge as kn
        import json as _json
        k = kn.Knowledge(Path(a.project))
        sub, rest = (a.args[0] if a.args else "index"), a.args[1:]
        if sub == "where":
            print(k.dir)
        elif sub == "index":
            k.rebuild()
            print((k.dir / "INDEX.md").read_text())
        elif sub == "show" and rest:
            print(_json.dumps(k.node(rest[0]), indent=1))
        elif sub == "recall" and rest:
            print(_json.dumps(k.recall(" ".join(rest)), indent=1))
        elif sub == "export" and rest:
            print(f"wrote {k.export(Path(rest[0]))}")
        elif sub == "import" and rest:
            print(f"added {k.import_(Path(rest[0]))} fixes to {k.dir}")
        else:
            ap.error("knowledge: where | index | show NODE | recall TEXT | export PATH | import PATH")
        return

    if a.command == "traces":  # the searchable trace store + UI, in the foreground
        answers = load_answers(a.answers) if a.answers else None
        print(f"trace store + UI on http://127.0.0.1:{a.port}  (OTLP/HTTP: /v1/traces)")
        serve_traces(out / "traces.db", a.port, load_defaults(answers, a.target), background=False)
        return
    if a.command == "load":
        answers = load_answers(a.answers) if a.answers else None
        d = load_defaults(answers, a.target)
        over = {k: v for k, v in {"path": a.path, "field": a.field, "corpus": a.corpus, "corpus_field": a.corpus_field}.items() if v}
        spec = loadgen.LoadSpec(**{**d, **over, "profile": a.profile, "rps": a.rps, "duration_s": a.duration, "concurrency": a.concurrency,
                                   "replay": a.replay, "guard": a.guard})
        print(loadgen.run(spec).summary())
        return

    answers = load_answers(a.answers)
    store = Store(out / "context.db")
    gate = Gate(store, answers.get("approval", {}).get("policy", "ask"))
    from . import privacy as privmod, review as rev
    priv = privmod.for_project(answers, out)
    if a.command in ("run", "collect"):
        if rev.needs_review(priv, answers):  # the developer sees what the agent would get, here, before it's stored
            pending = rev.fresh_pending(out)
            collect(answers, pending, gate, priv)
            rev.commit(pending, store, rev.ask_terminal(rev.disclosure(pending, answers)), "the developer, in a terminal")
        else:
            collect(answers, store, gate, priv)
    if a.command == "run":
        rspec = answers["replica"]
        server = None
        if rspec.get("tracing"):
            rspec["tracing"].setdefault("store", f"http://127.0.0.1:{a.port}")  # the replica exports to the store we start
            # a replica in a container reaches the store via the host's address, so it must not listen on 127.0.0.1 only
            server = serve_traces(out / "traces.db", a.port, load_defaults(answers, None), background=True,
                                  bind=rspec["tracing"].get("bind"))
        rep = Replica(rspec, store, out)
        faultproxy.ensure(answers, store)
        try:
            if rep.up():
                try:
                    replay(rep, answers, store, out, a.duration, priv=priv)
                finally:
                    rep.stop()
            store.finding("replica", "leads", leads(store))
        finally:
            faultproxy.stop_all()
            if server:
                server.should_exit = True
    path = context.write(store, answers, out / "CONTEXT.md")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
