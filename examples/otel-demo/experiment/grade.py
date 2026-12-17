"""Grades one fix the same way for every arm: build the replica from the trial copy of the shop, replay
production-shaped traffic, and score what customers would see.

    uv run python examples/otel-demo/experiment/grade.py ANSWERS OUT_DIR DURATION_S [MODE]

Modes (set per bug in bugs/<bug>.env):
  outage   checkout orders at peak rate with a payment outage (20 s in, 90 s long). Orders accepted as pending during
           the outage are the feature working; orders that go pending or wait 8 s after the gateway is back are the bug.
           Scored on orders started once the gateway was back.
  latency  payment charges at peak rate with production's customers. Scored on the healthy charges (accepted ones):
           how many took over 1 s and over 2 s. Declined cards are expected and not counted against the fix.

Prints one JSON line with "score" (bad_share, slow_share, p95_ms, error_share, n) plus the details."""
from __future__ import annotations

import json
import os
import sys
from functools import partial
from pathlib import Path

import anyio

from prodproxy import mcp_server as m

OUTAGE_START_S, OUTAGE_FOR_S, LATE_S = 20, 90, 60


def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]) if xs else None


def share(n: int, total: int) -> float | None:
    return round(n / total, 3) if total else None


def orders_stats(orders: list[dict]) -> dict:
    done = [o for o in orders if o["status"] != "error"]
    ms = [o["ms"] for o in done]
    n = len(orders)
    return {"orders": n, "pending_share": share(sum(o["status"] == "pending" for o in done), n),
            "error_share": share(sum(o["status"] == "error" for o in orders), n),
            "slow_share_over_5s": share(sum(x > 5000 for x in ms), n),
            "p50_ms": pct(ms, .5), "p95_ms": pct(ms, .95), "max_ms": round(max(ms)) if ms else None}


def score_outage(orders: list[dict]) -> dict:
    back = OUTAGE_START_S + OUTAGE_FOR_S
    after = orders_stats([o for o in orders if o["t_s"] >= back])
    return {"score": {"n": after["orders"], "bad_share": after["pending_share"], "slow_share": after["slow_share_over_5s"],
                      "p95_ms": after["p95_ms"], "error_share": after["error_share"]},
            "after_outage": after, "late": orders_stats([o for o in orders if o["t_s"] >= back + LATE_S]),
            "during_outage": orders_stats([o for o in orders if OUTAGE_START_S <= o["t_s"] < back])}


def score_latency(charges: list[dict]) -> dict:
    ok = [c for c in charges if c["status"] == "ok"]
    ms = [c["ms"] for c in ok]
    declined = [c for c in charges if c["status"] == "declined"]
    return {"score": {"n": len(ok), "bad_share": share(sum(x > 1000 for x in ms), len(ok)),
                      "slow_share": share(sum(x > 2000 for x in ms), len(ok)), "p95_ms": pct(ms, .95),
                      "error_share": share(sum(c["status"] == "error" for c in charges), len(charges))},
            "healthy": {"charges": len(ok), "p50_ms": pct(ms, .5), "p95_ms": pct(ms, .95), "max_ms": round(max(ms)) if ms else None},
            "declined": {"charges": len(declined), "p95_ms": pct([c["ms"] for c in declined], .95),
                         "max_ms": round(max(c["ms"] for c in declined)) if declined else None}}


def main() -> None:
    answers, out, duration = sys.argv[1], sys.argv[2], int(sys.argv[3])
    mode = sys.argv[4] if len(sys.argv) > 4 else "outage"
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
            rows = [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []
            scored = score_latency(rows) if mode == "latency" else score_outage(rows)
            result = {"built": True, "mode": mode, **scored,
                      "replay": {k: v for k, v in (replay.get("result") or {}).items() if k != "logs"}}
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
