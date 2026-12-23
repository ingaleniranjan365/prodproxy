#!/usr/bin/env python3
"""Turn a judged run into one verdict per arm, and score arms the way the Konwinski Prize does.

Verdicts, per arm:
  fixed        the target check passes (fail-to-pass) and nothing else got worse (pass-to-pass)
  not_fixed    the agent claimed a fix, but the target check still fails
  regressed    the target check passes, but something that passed on the original now fails
  unconfirmed  the agent said it could not confirm a fix (FIX_STATUS: unconfirmed); not graded as wrong

Score (K Prize): (fixed - wrong - unconfirmed/10000) / cases, where wrong = not_fixed + regressed,
and -1 when nothing was fixed. A wrong fix costs as much as a right one earns; saying "unconfirmed" costs almost nothing.

Usage:
  verdict.py RUN_DIR [--scenario NAME]       print verdicts for one run (RUN_DIR has judge/judge.json, <arm>/report.md)
  verdict.py --score runs.csv                score each arm over the tracker
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

SPEED_FLOOR = 0.85  # a fix may lose at most 15% of the original's median requests per second

# Fail-to-pass: the check that fails on the original and must pass after the fix, per scenario.
TARGETS = {
    "restart-loss": ("no keys lost after a clean restart or kill -9",
                     lambda v: _r(v, "lost_after_restart") == 0 and _r(v, "lost_after_crash") == 0),
    "merge-stale": ("no stale or missing reads during or after merges",
                    lambda v: _s(v) is not None and _s(v) == 0),
    "big-values-20kb": ("every big value acknowledged is stored and read back",
                   lambda v: (v.get("big_values") or {}).get("big_lost") == 0
                   and (v.get("big_values") or {}).get("big_rejected") == 0),
    "big-values": ("every big value acknowledged is stored and read back",
                   lambda v: (v.get("big_values") or {}).get("big_lost") == 0
                   and (v.get("big_values") or {}).get("big_rejected") == 0),
}


def _r(v, k):
    return (v.get("reliability") or {}).get(k)


def _s(v):
    x = v.get("sustained")
    if not x or "error" in x:
        return None
    return x["stale_reads_live"] + x["missing_reads_live"] + x["final_stale"] + x["final_missing"]


def _rps(v):
    return (v.get("performance") or {}).get("requests_per_s")


# Pass-to-pass: checks that pass on the original must still pass.
def regressions(orig: dict, v: dict) -> list[str]:
    out = []
    if not v.get("built"):
        return ["does not build"]
    for k in ("lost_live", "not_acknowledged", "lost_after_restart", "lost_after_crash"):
        if _r(orig, k) == 0 and (_r(v, k) or 0) > 0:
            out.append(f"{k} {_r(v, k)} (original 0)")
    if _s(orig) == 0 and (_s(v) or 0) > 0:
        out.append(f"stale or missing reads {_s(v)} (original 0)")
    bo, bv = orig.get("big_values") or {}, v.get("big_values") or {}
    if bo and bv and bo.get("small_lost", 0) + bo.get("small_rejected", 0) == 0 \
            and bv.get("small_lost", 0) + bv.get("small_rejected", 0) > 0:
        out.append("small values lost or rejected")
    if _rps(orig) and _rps(v) is not None and _rps(v) < SPEED_FLOOR * _rps(orig):
        out.append(f"speed {_rps(v)} rps is below {int(SPEED_FLOOR * 100)}% of the original's {_rps(orig)}")
    return out


def claim(report: Path) -> str:
    """The FIX_STATUS line of the agent's final report (report.md, or the result in session.jsonl if not written yet)."""
    text = report.read_text(errors="replace") if report.exists() else ""
    session = report.parent / "session.jsonl"
    if not text and session.exists():
        for line in session.read_text(errors="ignore").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "result":
                text = str(e.get("result", ""))
    m = re.search(r"FIX_STATUS:\s*(confirmed|unconfirmed)", text, re.I)
    return m.group(1).lower() if m else "confirmed"  # runs before FIX_STATUS existed all claimed a fix


def verdicts(run: Path, scenario: str) -> dict:
    judged = json.loads((run / "judge" / "judge.json").read_text())
    orig = judged["original"]
    graded = scenario not in TARGETS  # judges for other projects grade each version themselves (f2p, p2p_failures)
    if graded and "f2p" not in orig:
        raise KeyError(f"no target check for scenario {scenario}, and its judge does not grade (f2p)")
    label, target = TARGETS.get(scenario, ("the judge's target check", lambda v: bool(v.get("f2p"))))
    out = {}
    for arm, v in judged.items():
        if arm == "original":
            continue
        f2p = bool(v.get("built")) and target(v)
        p2p = list(v.get("p2p_failures", [])) if graded else regressions(orig, v)
        c = claim(run / arm / "report.md")
        if c == "unconfirmed":
            verdict = "unconfirmed"
        elif not f2p:
            verdict = "not_fixed"
        elif p2p:
            verdict = "regressed"
        else:
            verdict = "fixed"
        out[arm] = {"verdict": verdict, "f2p": f2p, "p2p_failures": p2p, "claim": c, "target": label}
    out["original_target_passes"] = target(orig)  # must be False, or the case is invalid
    return out


def score(fixed: int, wrong: int, unconfirmed: int) -> float:
    if fixed == 0:
        return -1.0
    return (fixed - wrong - unconfirmed / 10_000) / (fixed + wrong + unconfirmed)


SWEREB_SINCE = "20261223-0855"
# runs where an arm hit the old 50-minute agent limit (before it was doubled for both arms): run again, not counted
SWEREB_RERUN = {"20261223-1058-t03"}


def _prodproxy_unused(row: dict) -> bool:
    r = row.get("reproduced", "")
    return r == "no CONTEXT.md" or r == "prodproxy calls: 0"


def score_tracker(path: Path) -> None:
    rows = list(csv.DictReader(path.open()))
    # a run where the prodproxy arm never called prodproxy says nothing about prodproxy: drop every arm of that run
    unused = {r["run_id"] for r in rows if not r.get("arm", "").startswith("plain") and _prodproxy_unused(r)}
    # SWE-rebench runs before prodproxy's local evidence and the "Use prodproxy" note measured a different setup
    unused |= {r["run_id"] for r in rows if r.get("case_id", "").startswith("swereb") and r["run_id"] < SWEREB_SINCE}
    unused |= {r["run_id"] for r in rows if r["run_id"] in SWEREB_RERUN}
    by_arm: dict[str, dict[str, int]] = {}
    for row in rows:
        if row.get("verdict") in ("", None) or row["run_id"] in unused:
            continue
        # the SWE-rebench control (ordinary, code-visible bugs) is scored on its own line, never mixed into the main score
        arm = ("SWE-rebench control, " + row["arm"]) if row.get("case_id", "").startswith("swereb") else row["arm"]
        n = by_arm.setdefault(arm, {"fixed": 0, "wrong": 0, "unconfirmed": 0})
        if row["verdict"] == "fixed":
            n["fixed"] += 1
        elif row["verdict"] in ("not_fixed", "regressed"):
            n["wrong"] += 1
        elif row["verdict"] == "unconfirmed":
            n["unconfirmed"] += 1
    for arm, n in by_arm.items():
        print(f"{arm}: fixed {n['fixed']}, wrong {n['wrong']}, unconfirmed {n['unconfirmed']}, "
              f"score {score(n['fixed'], n['wrong'], n['unconfirmed']):.3f}")
    if unused:
        print(f"left out: {len(unused)} run(s) where prodproxy was never called")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run", nargs="?")
    ap.add_argument("--scenario")
    ap.add_argument("--score")
    ap.add_argument("--line", action="store_true", help="print one line: arm verdict, ...")
    a = ap.parse_args()
    if a.score:
        score_tracker(Path(a.score))
        return
    run = Path(a.run)
    scenario = a.scenario or next((s for s in TARGETS if run.name.endswith(s)), None) or (
        run.name.rsplit("-", 2)[-2] + "-" + run.name.rsplit("-", 1)[-1] if "-" in run.name else None)
    if not scenario:
        sys.exit(f"name the scenario with --scenario (one of {', '.join(TARGETS)})")
    v = verdicts(run, scenario)
    if a.line:
        print(", ".join(f"{arm} {x['verdict']}" for arm, x in v.items() if isinstance(x, dict))
              + ("" if not v["original_target_passes"] else " (INVALID CASE: the original passes the target check)"))
    else:
        print(json.dumps(v, indent=1))


if __name__ == "__main__":
    main()
