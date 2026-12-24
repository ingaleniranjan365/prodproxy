"""List every task in the SWE-rebench split cached on this machine, with its issue text, so tasks can be chosen by
kind (for example, flows that cross several modules or services) instead of in shuffled order. Writes tasks.jsonl and
RESULTS.md to --out. Run through suite/research.sh as SCENARIO=prodproxy.swereb_list."""
import argparse
import json
import random
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--cache", default=str(Path.home() / ".cache/prodproxy/swereb/tasks"))
a = ap.parse_args()
tasks = sorted(str(p.parent) for p in Path(a.cache).rglob("task.toml"))
order = list(tasks)
random.Random(20261222).shuffle(order)  # the same order suite/swerebench.sh uses for tNN
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
rows = []
for t in tasks:
    p = Path(t)
    ins = (p / "instruction.md").read_text(errors="replace") if (p / "instruction.md").exists() else ""
    df = (p / "environment" / "Dockerfile")
    rows.append({"t": f"t{order.index(t) + 1:02d}", "name": p.name, "instruction": ins[:6000],
                 "dockerfile_from": next((l.split()[1] for l in df.read_text().splitlines() if l.upper().startswith("FROM")), "")
                 if df.exists() else ""})
rows.sort(key=lambda r: r["t"])
with open(out / "tasks.jsonl", "w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")
(out / "RESULTS.md").write_text(f"# SWE-rebench tasks\n\n{len(rows)} tasks listed in tasks.jsonl.\n")
print(f"{len(rows)} tasks")
