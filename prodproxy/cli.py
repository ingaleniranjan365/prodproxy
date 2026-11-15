"""prodproxy run --answers answers.yaml

interview -> approved reads of logs, metrics, DB, traces -> SQLite -> replica + production-shaped load -> CONTEXT.md
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import context
from .approve import Gate
from .interview import load_answers
from .replica import Replica, run_load
from .sources import db as dbsrc
from .sources import logs as logsrc
from .sources import metrics as msrc
from .sources import traces as tsrc
from .store import Store


def collect(a: dict, store: Store, gate: Gate) -> None:
    for section, values in a.items():
        if isinstance(values, dict):
            for k, v in values.items():
                store.answer(section, k, v)

    # --- logs (most important) ---
    L = a.get("logs", {})
    if L.get("links"):
        tpl = logsrc.learn_openobserve(L["links"])
        end = datetime.now(timezone.utc)
        example = logsrc.openobserve_link(tpl, f"SELECT * FROM \"{tpl['stream']}\" WHERE level = 'error'", end - timedelta(hours=1), end)
        store.finding("logs", "openobserve_template", tpl)
        store.finding("logs", "openobserve_example_link", example)
        store.source("logs", "openobserve-links", {"base": tpl["base"], "org": tpl["org"], "stream": tpl["stream"]}, "pattern learned")
    if L.get("mode") == "file" and gate.ok("logs", "read log file", L["path"]):
        events = logsrc.read_jsonl(Path(L["path"]))
        store.finding("logs", "traffic_shape", logsrc.traffic_shape(events))
        store.source("logs", "file", {"path": L["path"]}, f"{len(events)} events read")
    elif L.get("mode") == "openobserve-api" and gate.ok("logs", "search OpenObserve", L["base_url"]):
        end = datetime.now(timezone.utc)
        hits = logsrc.openobserve_search(L["base_url"], L["org"], L["sql"], end - timedelta(hours=L.get("hours", 24)), end, L["token_env"])
        store.finding("logs", "traffic_shape", logsrc.traffic_shape(hits))
        store.source("logs", "openobserve-api", {"base_url": L["base_url"], "token_env": L["token_env"]}, f"{len(hits)} hits")

    # --- metrics ---
    M = a.get("metrics", {})
    if M.get("mode") == "scrape" and gate.ok("metrics", "scrape /metrics", M["url"]):
        samples = msrc.scrape(M["url"], M.get("prefix"))
        hl = {k: v for k, v in samples.items() if "_bucket" not in k and "_created" not in k}
        for h in M.get("histograms", []):
            hl[h] = msrc.summarise_histogram(samples, h)
        store.finding("metrics", "highlights", hl)
        store.source("metrics", "scrape", {"url": M["url"]}, f"{len(samples)} samples")
    elif M.get("mode") == "prometheus" and gate.ok("metrics", "run PromQL", M["base_url"]):
        store.finding("metrics", "highlights", {q: msrc.promql(M["base_url"], q, M.get("token_env")) for q in M.get("queries", [])})
        store.source("metrics", "prometheus", {"base_url": M["base_url"]}, "queried")
    elif M.get("mode") == "manual":
        qs = msrc.default_queries(a["service"]["name"])
        store.finding("metrics", "requested_queries", qs)
        store.source("metrics", "manual", {"queries": len(qs)}, "waiting for user to run and paste results")

    # --- db (non-prod, read-only, verified) ---
    D = a.get("db", {})
    if D.get("mode") == "sqlite" and gate.ok("db", "open read-only and profile shape", D["path"]):
        store.finding("db", "profile", dbsrc.sqlite_profile(D["path"]))
        store.source("db", "sqlite", {"path": D["path"]}, "read-only verified")
    elif D.get("mode") == "postgres" and gate.ok("db", "connect read-only and profile shape", f"DSN from ${D['dsn_env']}"):
        store.finding("db", "profile", dbsrc.postgres_profile(D["dsn_env"]))
        store.source("db", "postgres", {"dsn_env": D["dsn_env"]}, "read-only verified")

    # --- traces ---
    if gate.ok("traces", "scan repo + local ports for tracing", a["service"]["repo"]):
        t = tsrc.detect(Path(a["service"]["repo"]))
        for k, v in t.items():
            store.finding("traces", k, v)
        store.source("traces", "detect", {}, "found" if t["tracing_found"] else "none found")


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
    if not t.get("tracing_found"):
        out.append("No tracing: you can see that requests are slow, not why. " + (t.get("recommendation") or ""))
    load = rep.get("load_result", {})
    if load.get("latency_ms", {}).get("p50") and lat.get("p50") and load["latency_ms"]["p50"] > 1.5 * lat["p50"]:
        out.append("The replica is slower than production at the same request shape. Check shared dependencies and CPU on this laptop.")
    return out or ["Nothing stands out yet; collect more production history."]


def main() -> None:
    ap = argparse.ArgumentParser(prog="prodproxy")
    ap.add_argument("command", choices=["run", "collect", "context"])
    ap.add_argument("--answers")
    ap.add_argument("--out", default=".prodproxy")
    ap.add_argument("--duration", type=int, default=40, help="seconds of replayed load")
    a = ap.parse_args()
    answers = load_answers(a.answers)
    out = Path(a.out)
    store = Store(out / "context.db")
    gate = Gate(store, answers.get("approval", {}).get("policy", "ask"))

    if a.command in ("run", "collect"):
        collect(answers, store, gate)
    if a.command == "run":
        rspec, load = answers["replica"], answers["load"]
        rep = Replica(rspec, store, out)
        if rep.up():
            try:
                res = run_load(rep.port, load, store.latest("logs").get("traffic_shape", {}), float(load.get("scale", 1.0)), a.duration)
                store.finding("replica", "port", rep.port)
                store.finding("replica", "load_result", res)
            finally:
                rep.stop()
        store.finding("replica", "leads", leads(store))
    path = context.write(store, answers, out / "CONTEXT.md")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
