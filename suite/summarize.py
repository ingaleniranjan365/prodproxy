#!/usr/bin/env python3
"""RESULTS.md for one run: each arm's time, cost and changes, a blindness check, and the judge's table.

  summarize.py RUN_DIR TITLE ARM [ARM ...]
"""
import json, os, re, sys
from pathlib import Path
run, title, arms = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
lines = [f"# {title} ({run.name})", "", "Ticket (both arms):", "",
         *["> " + l for l in (run / arms[0] / "ticket.txt").read_text().splitlines()], ""]
lines += ["| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |", "|---|---|---|---|---|"]
for a in arms:
    res = {}
    for l in (run / a / "session.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "result":
            res = e
    secs = int((run / a / "seconds").read_text()) if (run / a / "seconds").exists() else 0
    diff = (run / a / "fix.diff").read_text(errors="ignore").count("\n") if (run / a / "fix.diff").exists() else 0
    src = (run / a / "source.diff").read_text(errors="ignore").splitlines() if (run / a / "source.diff").exists() else []
    plus = sum(1 for l in src if l.startswith("+") and not l.startswith("+++"))
    minus = sum(1 for l in src if l.startswith("-") and not l.startswith("---"))
    cost = res.get("total_cost_usd")
    lines.append(f"| {a} | {secs // 60} | {'?' if cost is None else round(cost, 2)} | +{plus} / -{minus} | {diff} |")
    (run / a / "report.md").write_text(str(res.get("result", "(no final report: the agent was stopped or failed)")))
audit = []
for a in arms:
    trial = f"/{os.environ.get('EXP_NAME', 'lsmdb-exp')}/trial-{a}"
    own_results = f".claude/projects/-{str(Path.home()).strip('/').replace('/', '-')}-{os.environ.get('EXP_NAME', 'lsmdb-exp')}-trial-{a}/"
    bad = []
    for l in (run / a / "session.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except json.JSONDecodeError:
            continue
        for c in (e.get("message") or {}).get("content", []) if e.get("type") == "assistant" else []:
            if c.get("type") != "tool_use" or c.get("name", "").startswith("mcp__"):
                continue
            text = json.dumps(c.get("input"))
            for path in re.findall(r"(?<![\w.])(?:/Users|/home|~)/[^\s\"'|;)]+", text):
                if trial not in path and own_results not in path:
                    bad.append(f"{c['name']}: {path}")
    audit.append(f"- {a}: {len(bad)} tool call(s) named a path outside its trial copy" + "".join(f"\n  - `{b}`" for b in bad[:20]))
lines += ["", "Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):", "", *audit]
judge = run / "judge" / "JUDGE.md"
lines += ["", judge.read_text() if judge.exists() else "(no judge results)", "",
          "Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md."]
(run / "RESULTS.md").write_text("\n".join(lines))
print("\n".join(lines))
