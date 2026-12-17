"""Grades one fix the same way for every arm: build the checkout replica from the shop's working copy, replay
production-shaped orders with the same payment outage (20 s in, 60 s long), and measure how checkout behaves
once the gateway is back.

    uv run python examples/otel-demo/experiment/grade.py ANSWERS OUT_DIR DURATION_S

Prints one JSON line. "recovery" covers orders started 30 s or more after the outage ended."""
from __future__ import annotations

import json
import os
import sys
from functools import partial
from pathlib import Path

import anyio

from prodproxy import mcp_server as m

OUTAGE_START_S, OUTAGE_FOR_S, SETTLE_S = 20, 60, 30


def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]) if xs else None


def stats(orders: list[dict]) -> dict:
    done = [o for o in orders if o["status"] != "error"]
    ms = [o["ms"] for o in done]
    n = len(orders)
    return {"orders": n,
            "pending_share": round(sum(o["status"] == "pending" for o in done) / n, 3) if n else None,
            "error_share": round(sum(o["status"] == "error" for o in orders) / n, 3) if n else None,
            "slow_share_over_5s": round(sum(x > 5000 for x in ms) / n, 3) if n else None,
            "p50_ms": pct(ms, .5), "p95_ms": pct(ms, .95), "max_ms": round(max(ms)) if ms else None}


def main() -> None:
    answers, out, duration = sys.argv[1], sys.argv[2], int(sys.argv[3])
    Path(out).mkdir(parents=True, exist_ok=True)
    log = Path(out) / "orders.jsonl"
    log.unlink(missing_ok=True)
    os.environ["ORDERS_LOG"] = str(log.resolve())
    result: dict = {}
    try:
        started = json.loads(anyio.run(partial(m.start_replica, answers_path=answers, out_dir=out)))
        if not started.get("healthy"):
            result = {"built": False, "replica_log_tail": str(started)[-1500:]}
        else:
            anyio.run(partial(m.collect_production_signals, answers_path=answers, out_dir=out))
            replay = json.loads(anyio.run(partial(m.replay_load, label="grade", duration_s=duration, answers_path=answers, out_dir=out)))
            orders = [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []
            back = OUTAGE_START_S + OUTAGE_FOR_S + SETTLE_S
            result = {"built": True, "all": stats(orders), "recovery": stats([o for o in orders if o["t_s"] >= back]),
                      "replay": replay.get("result")}
    except Exception as e:  # a fix that breaks the build or the service is a result, not a crash
        result = {"built": False, "error": f"{type(e).__name__}: {str(e)[:800]}"}
    finally:
        try:
            anyio.run(partial(m.stop_replica, answers_path=answers, out_dir=out))
        except Exception:
            pass
    print(json.dumps(result))


if __name__ == "__main__":
    main()
