"""Summarises an experiment folder: one row per trial, then the mean per arm. Writes RESULTS.md next to the trials.

    uv run python examples/otel-demo/experiment/summarise.py .prodproxy/experiments/<run>"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path


def session(path: Path) -> dict:
    res = {}
    if path.exists():
        for ln in path.read_text(errors="replace").splitlines():
            if '"type":"result"' in ln.replace(" ", ""):
                try:
                    res = json.loads(ln)
                except json.JSONDecodeError:
                    pass
    u = res.get("usage", {}) or {}
    return {"turns": res.get("num_turns"), "minutes": round(res["duration_ms"] / 60000, 1) if res.get("duration_ms") else None,
            "cost_usd": round(res["total_cost_usd"], 2) if res.get("total_cost_usd") is not None else None,
            "output_tokens": u.get("output_tokens"), "finished": res.get("subtype")}


def main() -> None:
    run = Path(sys.argv[1])
    rows = []
    for t in sorted(p for p in run.iterdir() if p.is_dir()):
        try:
            g = json.loads((t / "grade.json").read_text())
        except (OSError, json.JSONDecodeError):
            g = {}  # not graded (yet): the run stopped during or before grading
        rec = g.get("after_outage", {})
        diff = (t / "fix.diff").read_text() if (t / "fix.diff").exists() else ""
        rows.append({"trial": t.name, "arm": t.name.rsplit("-", 1)[0], **session(t / "session.jsonl"),
                     "built": g.get("built"), "pending_after": rec.get("pending_share"), "slow_after": rec.get("slow_share_over_5s"),
                     "p95_after_ms": rec.get("p95_ms"), "errors_after": rec.get("error_share"),
                     "diff_lines": sum(1 for ln in diff.splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))})
    cols = ["trial", "finished", "turns", "minutes", "cost_usd", "output_tokens", "diff_lines", "built",
            "pending_after", "slow_after", "p95_after_ms", "errors_after"]
    md = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join("" if r.get(c) is None else str(r[c]) for c in cols) + " |" for r in rows]
    md += ["", "Mean per arm (trials that built):", "", "| arm | trials | built | pending_after | slow_after | p95_after_ms | minutes | cost_usd |", "|---|---|---|---|---|---|---|---|"]
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm]
        ok = [r for r in rs if r["built"]]
        mean = lambda k, rr: round(statistics.mean(v for v in (r[k] for r in rr) if v is not None), 3) if any(r[k] is not None for r in rr) else ""
        md.append(f"| {arm} | {len(rs)} | {len(ok)} | {mean('pending_after', ok)} | {mean('slow_after', ok)} | {mean('p95_after_ms', ok)} | {mean('minutes', rs)} | {mean('cost_usd', rs)} |")
    md += ["", "After = orders started once the replayed 90 s payment outage had ended (peak load, 4x today's quiet traffic).",
           "pending_after: share of those orders still accepted as payment pending. slow_after: share that took over 5 s."]
    (run / "RESULTS.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
