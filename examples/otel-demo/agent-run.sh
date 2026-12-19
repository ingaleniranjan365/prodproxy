#!/usr/bin/env bash
# Hands a production ticket to Claude Code (headless) with prodproxy connected over MCP, and logs the whole session.
# Run from anywhere; expects ~/portfolio/prodproxy and ~/portfolio/opentelemetry-demo, with the shop running.
#   bash examples/otel-demo/agent-run.sh            # starts in the background, keeps the Mac awake
#   tail -f ~/portfolio/prodproxy/.prodproxy/agent/agent-run.log
#   MODEL=claude-opus-4-8 bash examples/otel-demo/agent-run.sh   # another model (default: claude-opus-5-5)
set -euo pipefail
PP="$(cd "$(dirname "$0")/../.." && pwd)"
DEMO="$(cd "$PP/../opentelemetry-demo" && pwd)"
OUT="$PP/.prodproxy/agent"
mkdir -p "$OUT"

cat > "$OUT/mcp.json" <<EOF
{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "$PP", "run", "prodproxy-mcp"], "env": {"PRODPROXY_PLAIN_FIRST": "advise"}}}}
EOF

TICKET='Production ticket: since a short payment-gateway outage this morning, customers say checkout hangs for several seconds and their orders show "payment pending", even after the gateway came back.

You are working in this repository (the shop). Use the prodproxy MCP tools to work on it like an on-call engineer:
1. Reproduce it in a local replica of the checkout service: answers file examples/otel-demo/checkout.answers.yaml, output folder .prodproxy/agent (both paths are relative to prodproxy, pass them as given). prodproxy replays the recorded production incident in front of the replica.
2. Find the root cause in this repository from production'"'"'s logs and traces, the replica'"'"'s traces and logs, and the code (src/checkout).
3. Fix it in src/checkout. Keep the behaviour customers rely on; only fix the defect.
4. Rebuild the replica (start_replica again) and replay the same load with label "after" to prove the fix. Compare with production and with your "before" replay.
Do not change prodproxy, the answers file or the incident replay. Work only in this repository.
At the end, report: the root cause in two or three sentences, the diff, and the before/after numbers from compare_with_production.'

[ -n "${PRODPROXY_LOGS_PASSWORD:-}" ] || echo "note: PRODPROXY_LOGS_PASSWORD is not set, so prodproxy will skip production logs (see examples/otel-demo/opensearch-readonly.sh)"

cd "$DEMO"
nohup caffeinate -i env MCP_TOOL_TIMEOUT=1800000 claude -p "$TICKET" \
  --model "${MODEL:-claude-opus-5-5}" \
  --mcp-config "$OUT/mcp.json" \
  --allowedTools "mcp__prodproxy" "Read" "Grep" "Glob" "Edit" "Bash(git diff:*)" "Bash(git status:*)" \
  --output-format stream-json --verbose --max-turns 80 \
  > "$OUT/agent-run.log" 2>&1 &
echo "started (pid $!). Log: $OUT/agent-run.log"
