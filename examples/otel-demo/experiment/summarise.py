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
        rec = g.get("score") or {}
        if not rec and g.get("after_outage"):  # graded before scores were named the same for every bug
            a = g["after_outage"]
            rec = {"bad_share": a.get("pending_share"), "slow_share": a.get("slow_share_over_5s"), "p95_ms": a.get("p95_ms"), "error_share": a.get("error_share")}
        diff = (t / "fix.diff").read_text() if (t / "fix.diff").exists() else ""
        rows.append({"trial": t.name, "arm": t.name.rsplit("-", 1)[0], **session(t / "session.jsonl"),
                     "built": g.get("built"), "bad": rec.get("bad_share"), "slow": rec.get("slow_share"),
                     "p95_ms": rec.get("p95_ms"), "errors": rec.get("error_share"),
                     "diff_lines": sum(1 for ln in diff.splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))})
    cols = ["trial", "finished", "turns", "minutes", "cost_usd", "output_tokens", "diff_lines", "built",
            "bad", "slow", "p95_ms", "errors"]
    md = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join("" if r.get(c) is None else str(r[c]) for c in cols) + " |" for r in rows]
    md += ["", "Mean per arm (trials that built):", "", "| arm | trials | built | bad | slow | p95_ms | minutes | cost_usd |", "|---|---|---|---|---|---|---|---|"]
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm]
        ok = [r for r in rs if r["built"]]
        mean = lambda k, rr: round(statistics.mean(v for v in (r[k] for r in rr) if v is not None), 3) if any(r[k] is not None for r in rr) else ""
        md.append(f"| {arm} | {len(rs)} | {len(ok)} | {mean('bad', ok)} | {mean('slow', ok)} | {mean('p95_ms', ok)} | {mean('minutes', rs)} | {mean('cost_usd', rs)} |")
    md += ["", "What bad and slow mean depends on the bug's grader (grade.py):",
           "outage: orders started after the replayed payment outage; bad = still accepted as pending, slow = over 5 s.",
           "latency: healthy (accepted) charges; bad = over 1 s, slow = over 2 s. Declined cards don't count against a fix."]
    (run / "RESULTS.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
