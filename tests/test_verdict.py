"""Verdicts and the K Prize score, checked against LSM-DB runs 1 and 3."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "suite"))
import verdict  # noqa: E402

R = ROOT / "examples" / "lsmdb" / "results"
v1 = verdict.verdicts(R / "20261219-run1", "restart-loss")
assert v1["plain"]["verdict"] == "regressed", v1
assert v1["prodproxy"]["verdict"] == "fixed", v1
assert v1["original_target_passes"] is False
v3 = verdict.verdicts(R / "20261220-run3-merge-stale", "merge-stale")
assert v3["plain"]["verdict"] == v3["prodproxy"]["verdict"] == "fixed", v3
assert verdict.score(0, 0, 5) == -1.0
assert verdict.score(9, 0, 111) == (9 - 111 / 10_000) / 120
assert abs(verdict.score(2, 1, 0) - 1 / 3) < 1e-9
# a judge that grades itself (the orders API): verdicts come from its f2p and p2p_failures
import json, tempfile  # noqa: E402,E401
d = Path(tempfile.mkdtemp()) / "run"
(d / "judge").mkdir(parents=True)
(d / "judge" / "judge.json").write_text(json.dumps({
    "original": {"built": True, "f2p": False, "p2p_failures": []},
    "plain": {"built": True, "f2p": False, "p2p_failures": ["warehouse 4000 ms: p99 latency 3003 ms is over 2263 ms (fail fast)"]},
    "prodproxy": {"built": True, "f2p": True, "p2p_failures": []},
    "memory": {"built": True, "f2p": True, "p2p_failures": ["warehouse 2500 ms: p99 latency 2437 ms is over 2123 ms (fail fast)"]}}))
v = verdict.verdicts(d, "pgorders-phantom")
assert (v["plain"]["verdict"], v["prodproxy"]["verdict"], v["memory"]["verdict"]) == ("not_fixed", "fixed", "regressed"), v
assert v["original_target_passes"] is False
print("ALL OK (verdict)")
