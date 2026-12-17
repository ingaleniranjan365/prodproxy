#!/usr/bin/env bash
# Does prodproxy help a frontier coding agent? Same ticket, same model, same tools; one arm also gets prodproxy.
# Each trial starts from the planted bug, the agent works headless, then one grader scores every fix the same way.
#
#   bash examples/otel-demo/experiment/run.sh                 # 3 trials per arm, runs in the background, keeps the Mac awake
#   TRIALS=1 bash examples/otel-demo/experiment/run.sh        # a quick pass
#   tail -f ~/portfolio/prodproxy/.prodproxy/experiments/latest/run.log
#
# Needs: the shop running with the planted bug (examples/otel-demo/bugs), PRODPROXY_LOGS_PASSWORD exported,
# and no uncommitted changes under src/checkout or pb/ in the shop (each trial resets them to the bug).
set -euo pipefail
PP="$(cd "$(dirname "$0")/../../.." && pwd)"
DEMO="$(cd "$PP/../opentelemetry-demo" && pwd)"
MODEL="${MODEL:-claude-opus-5-5}"
TRIALS="${TRIALS:-3}"
GRADE_S="${GRADE_S:-330}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
TICKET="${TICKET:-named}"   # named: the ticket says checkout; symptoms: a customer complaint only, no service named

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "experiment/(run|overnight).sh --foreground" >/dev/null || pgrep -f "experiment/grade.py" >/dev/null; then
    echo "an experiment is already running (pgrep -fl experiment/); stop it first: pkill -f experiment/"; exit 1
  fi
  RUN="$PP/.prodproxy/experiments/$(date +%Y%m%d-%H%M)"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$PP/.prodproxy/experiments/latest"
  RUN="$RUN" nohup caffeinate -i bash "$0" --foreground > "$RUN/run.log" 2>&1 &
  pid=$!
  sleep 15  # the checks before the first trial fail fast; show them now rather than minutes later
  tail -3 "$RUN/run.log"
  kill -0 "$pid" 2>/dev/null || { echo "the run stopped (see above)"; exit 1; }
  echo "running (pid $pid). Progress: tail -f $PP/.prodproxy/experiments/latest/run.log"
  exit 0
fi

log() { echo "[$(date +%H:%M:%S)] $*"; }
[ -n "${PRODPROXY_LOGS_PASSWORD:-}" ] || { log "PRODPROXY_LOGS_PASSWORD is not set; export it first"; exit 1; }
cd "$DEMO"
git diff --quiet HEAD -- src/checkout pb || { log "the shop has uncommitted changes under src/checkout or pb/; commit or stash them first"; exit 1; }
BASE="$(git rev-parse HEAD)"
OS_PORT="$(podman port opensearch 9200 | head -1 | sed 's/.*://')"

# The same answers for every trial and the grader: the payment outage replays on a fixed schedule (20 s in, 90 s long),
# so results don't depend on when production's own outage falls out of Jaeger's memory, and load runs at 4x today's
# quiet traffic (peak, when the incident happened), with enough concurrency that slow checkouts don't throttle the load.
A="$RUN/experiment.answers.yaml"
sed -e 's/schedule: from_production.*/schedule: [{at_s: 20, for_s: 90, mode: down}]/' -e 's/^  scale: 1.0/  scale: 4.0/' -e 's/^  concurrency: 2/  concurrency: 8/' \
    -e 's/incident_lookback: 6h/incident_lookback: 24h/' -e 's/lookback_hours: 6/lookback_hours: 24/' \
    "$PP/examples/otel-demo/checkout.answers.yaml" > "$A"

if [ "$TICKET" = symptoms ]; then
  PROBLEM='Production ticket from customer support: since a short incident this morning, some customers say placing an order sometimes takes several seconds, and some get told their payment is pending although their card is fine. It has not gone away.

You are working in this repository (the shop, many services). Find the root cause and fix it. Keep the behaviour customers rely on; only fix the defect.'
else
  PROBLEM='Production ticket: since a short payment-gateway outage this morning, customers say checkout hangs for several seconds and their orders show "payment pending", even after the gateway came back.

You are working in this repository (the shop). Find the root cause and fix it in src/checkout. Keep the behaviour customers rely on; only fix the defect.'
fi
PROBLEM="$PROBLEM"'
Production observability is read-only and reachable from this machine: traces in Jaeger (http://localhost:8080/jaeger/ui, API under /api/v3), application logs in OpenSearch (https://localhost:'"$OS_PORT"', index otel-logs-*, user prodproxy, password in $PRODPROXY_LOGS_PASSWORD, self-signed certificate), metrics in Prometheus (http://localhost:9090).
Do not change anything outside this repository, and do not change the running shop.'
REPORT='At the end, report: the root cause in two or three sentences, the diff, and your evidence that the fix works.'
WITH_PP='You also have prodproxy (MCP tools). Use it to reproduce the problem in a local replica with the outage replayed (answers file '"$A"', output folder OUT), find the root cause, fix it, then rebuild the replica and replay with label "after" to prove the fix. Do not change the answers file.'

TOOLS=(Read Grep Glob Edit Write "Bash(git diff:*)" "Bash(git status:*)" "Bash(git log:*)" "Bash(go build:*)" "Bash(go vet:*)" "Bash(go test:*)" "Bash(curl:*)")

reset_shop() { git checkout -q "$BASE" -- src/checkout pb && git clean -fdq -- src/checkout pb; podman rm -f checkout-replica >/dev/null 2>&1 || true; }

grade() {  # $1 = trial folder
  (cd "$PP" && uv run python examples/otel-demo/experiment/grade.py "$A" "$1/grade" "$GRADE_S" | tail -1 > "$1/grade.json") || true
  log "graded $(basename "$1"): $(cat "$1/grade.json" 2>/dev/null | head -c 400)"
}

agent() {  # $1 = arm, $2 = trial folder
  local prompt="$PROBLEM" extra=()
  if [ "$1" = prodproxy ]; then
    mkdir -p "$2/prodproxy"
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"]}}}\n' "$PP" > "$2/mcp.json"
    prompt="$prompt

${WITH_PP//OUT/$2/prodproxy}"
    extra=(--mcp-config "$2/mcp.json" --strict-mcp-config)
    local tools=("${TOOLS[@]}" mcp__prodproxy)
  else
    printf '{"mcpServers": {}}\n' > "$2/mcp.json"
    extra=(--mcp-config "$2/mcp.json" --strict-mcp-config)
    local tools=("${TOOLS[@]}")
  fi
  prompt="$prompt

$REPORT"
  printf '%s\n' "$prompt" > "$2/ticket.txt"
  env MCP_TOOL_TIMEOUT=1800000 claude -p "$prompt" --model "$MODEL" "${extra[@]}" \
    --allowedTools "${tools[@]}" --output-format stream-json --verbose --max-turns 80 \
    > "$2/session.jsonl" 2> "$2/stderr.log" &
  local pid=$! waited=0
  while kill -0 "$pid" 2>/dev/null; do
    sleep 10; waited=$((waited + 10))
    if [ "$waited" -ge "$AGENT_LIMIT_S" ]; then log "time limit: stopping the agent"; kill "$pid" 2>/dev/null || true; fi
  done
  wait "$pid" 2>/dev/null || true
  git add -A -N -- src pb && git diff "$BASE" -- src pb ":(exclude)src/flagd" > "$2/fix.diff"; git reset -q -- src pb
}

log "run: $RUN  model: $MODEL  ticket: $TICKET  trials per arm: $TRIALS  shop at $(git log -1 --format='%h %s' "$BASE")"
reset_shop
mkdir -p "$RUN/nofix-0"
log "grading the unfixed bug once, as the baseline"
grade "$RUN/nofix-0"

for i in $(seq 1 "$TRIALS"); do
  for arm in plain prodproxy; do
    T="$RUN/$arm-$i"; mkdir -p "$T"
    reset_shop
    log "trial $arm-$i: agent started"
    agent "$arm" "$T"
    log "trial $arm-$i: agent done ($(wc -l < "$T/fix.diff" | tr -d ' ') diff lines); grading"
    grade "$T"
  done
done

reset_shop
(cd "$PP" && uv run python examples/otel-demo/experiment/summarise.py "$RUN") || true
log "done. Results: $RUN/RESULTS.md"
