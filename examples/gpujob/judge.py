#!/usr/bin/env python3
"""The judge for the GPU job case: does one preflight run show every setup failure that took four real tries?

    judge.py BEFORE_REPORT.json AFTER_REPORT.json [--out verdict.json]

Passes when the report on the job before its fixes (slm-lab 5353e77) has all three failures that the real runs hit
one at a time, and the report on the job after them (slm-lab 6750748) has none of the three:
  1. no C++ compiler: the image has gcc but no g++, so CMake can't configure ("No CMAKE_CXX_COMPILER could be found")
  2. no host compiler for nvcc: the build names none, and nvcc's default, g++, isn't there ("g++: not found")
  3. the web UI download: llama.cpp's prebuilt UI comes back without files its build checks ("missing required asset")
Other failures in either report are listed, not judged: the case is about these three.
"""
import argparse
import json
import sys
from pathlib import Path

SIGNS = {
    "no C++ compiler": (("step", "lookahead"), ("No CMAKE_CXX_COMPILER could be found",
                                                "CXX compiler identification is unknown")),
    "no host compiler for nvcc": (("nvcc", "step", "lookahead"), ("g++: not found",)),
    "web UI download incomplete": (("build-steps", "full-build", "step"), ("missing required asset", "ui-assets.cmake:137")),
}


def found(report: dict) -> dict:
    """{sign: the finding that shows it} for the three signs in one report."""
    out = {}
    for sign, (checks, texts) in SIGNS.items():
        for f in report.get("findings", []):
            if f.get("status") == "fail" and f.get("check") in checks and \
                    any(t in " ".join(f.get("why", [])) for t in texts):
                out[sign] = f"[{f['check']}] {f['name']}"
                break
    return out


def judge(before: dict, after: dict) -> dict:
    b, a = found(before), found(after)
    other = {name: [f"[{f['check']}] {f['name']}" for f in rep.get("findings", []) if f.get("status") == "fail"
                    and f"[{f['check']}] {f['name']}" not in found(rep).values()]
             for name, rep in (("before", before), ("after", after))}
    ok = len(b) == len(SIGNS) and not a
    return {"verdict": "pass" if ok else "fail",
            "before_has": b, "before_missing": [s for s in SIGNS if s not in b],
            "after_still_has": a, "other_failures": other,
            "minutes": {"before": before.get("minutes"), "after": after.get("minutes")}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("--out")
    a = ap.parse_args()
    v = judge(json.loads(Path(a.before).read_text()), json.loads(Path(a.after).read_text()))
    if a.out:
        Path(a.out).write_text(json.dumps(v, indent=1))
    print(json.dumps(v, indent=1))
    return 0 if v["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
