#!/usr/bin/env bash
# Copies an experiment run's shareable results into the repo: the table, and per trial the ticket, the fix and its grade.
# Session transcripts stay local. Usage: bash examples/otel-demo/experiment/publish.sh [.prodproxy/experiments/<run>]
set -euo pipefail
PP="$(cd "$(dirname "$0")/../../.." && pwd)"
RUN="$(cd "${1:-$PP/.prodproxy/experiments/latest}" && pwd -P)"
DEST="$PP/examples/otel-demo/experiment/results/$(basename "$RUN")"
mkdir -p "$DEST"
(cd "$PP" && uv run python examples/otel-demo/experiment/summarise.py "$RUN" > /dev/null)
cp "$RUN/RESULTS.md" "$RUN/experiment.answers.yaml" "$DEST/"
for t in "$RUN"/*/; do
  n="$(basename "$t")"; mkdir -p "$DEST/$n"
  for f in ticket.txt fix.diff grade.json; do [ -s "$t$f" ] && cp "$t$f" "$DEST/$n/"; done
  [ -s "$t/session.jsonl" ] && grep '"type":"result"' "$t/session.jsonl" | tail -1 | python3 -c 'import json,sys
r=json.loads(sys.stdin.read() or "{}"); print(json.dumps({k: r.get(k) for k in ("subtype","num_turns","duration_ms","total_cost_usd","usage")}, indent=1))' > "$DEST/$n/session-summary.json" || true
  [ -s "$t/session.jsonl" ] && grep -o '"type":"result".*"result":"[^"]*' "$t/session.jsonl" | tail -1 | sed 's/.*"result":"//' > "$DEST/$n/agent-report.txt" || true
done
echo "copied to $DEST"
