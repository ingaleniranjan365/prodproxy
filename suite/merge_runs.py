#!/usr/bin/env python3
"""Fold a machine's local results (.prodproxy/suite/runs.local.csv) into the published tracker, suite/runs.csv.

  python3 suite/merge_runs.py path/to/runs.local.csv

Rows are matched on run_id and arm: a new row is added, a known one is replaced (a re-judged run), and queued
placeholders for the same case and date are dropped once a real row arrives. Result folders are cut down to the run's
name, so no local paths are published.
"""
import csv
import re
import sys
from pathlib import Path

TRACKER = Path(__file__).resolve().parent / "runs.csv"


def main() -> None:
    src = Path(sys.argv[1])
    rows = list(csv.DictReader(TRACKER.open()))
    fields = list(rows[0].keys())
    index = {(r["run_id"], r["arm"]): i for i, r in enumerate(rows)}
    added = replaced = 0
    for r in csv.DictReader(src.open()):
        r = {k: r.get(k, "") for k in fields}
        r["result_dir"] = re.sub(r"^(\S+: )?/.*/", r"\1lsmdb-experiments/", r["result_dir"])
        key = (r["run_id"], r["arm"])
        if key in index:
            rows[index[key]] = r
            replaced += 1
        else:
            rows = [x for x in rows if not (x["case_id"] == r["case_id"] and x["arm"] == r["arm"]
                                            and x["result_dir"] in ("running", "queued") and x["date"] == r["date"])]
            rows.append(r)
            index = {(x["run_id"], x["arm"]): i for i, x in enumerate(rows)}
            added += 1
    with TRACKER.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"{added} added, {replaced} replaced; {len(rows)} rows in {TRACKER}")


if __name__ == "__main__":
    main()
