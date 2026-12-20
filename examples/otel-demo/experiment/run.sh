#!/usr/bin/env bash
# Does prodproxy help a frontier coding agent? Same ticket, same model, same tools; the arms differ only in prodproxy:
#   plain      Claude Code with the code and read access to production's observability
#   prodproxy  the same plus prodproxy's MCP tools (full playbook: replica and replays)
#   ladder     the same plus prodproxy with the laddered playbook (evidence first, replica only when needed)
# Each trial starts from the planted bug in a copy of the shop without git history (so the bug's commit can't be read),
# the agent works headless, then one grader scores every fix the same way.
#
#   BUG=checkout-retry bash examples/otel-demo/experiment/run.sh      # bugs: ls examples/otel-demo/experiment/bugs
#   BUG=payment-redos TICKET=symptoms ARMS="plain ladder" TRIALS=2 bash examples/otel-demo/experiment/run.sh
#   tail -f ~/portfolio/prodproxy/.prodproxy/experiments/latest/run.log
#
# Needs: the shop running (examples/otel-demo/experiment/overnight.sh brings it up), PRODPROXY_LOGS_PASSWORD exported,
# and no uncommitted changes in the shop's code apart from the live feature-flag file.
set -euo pipefail
PP="$(cd "$(dirname "$0")/../../.." && pwd)"
DEMO="$(cd "$PP/../opentelemetry-demo" && pwd)"
TRIAL="$(cd "$PP/.." && pwd)/shop-trial"
MODEL="${MODEL:-claude-opus-5-5}"
BUG="${BUG:-checkout-retry}"
TICKET="${TICKET:-named}"
ARMS="${ARMS:-plain prodproxy ladder}"
TRIALS="${TRIALS:-3}"
GRADE_S="${GRADE_S:-330}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
SPEC="$PP/examples/otel-demo/experiment/bugs/$BUG.env"
[ -f "$SPEC" ] || { echo "no such bug: $BUG (see $(dirname "$SPEC"))"; exit 1; }
# shellcheck source=/dev/null
source "$SPEC"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "experiment/(run|overnight).sh --foreground" >/dev/null || pgrep -f "experiment/grade.py" >/dev/null; then
    echo "an experiment is already running (pgrep -fl experiment/); stop it first: pkill -f experiment/"; exit 1
  fi
  RUN="$PP/.prodproxy/experiments/$(date +%Y%m%d-%H%M)-$BUG-$TICKET"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$PP/.prodproxy/experiments/latest"
  RUN="$RUN" nohup caffeinate -i -s bash "$0" --foreground > "$RUN/run.log" 2>&1 &
  pid=$!
  sleep 15  # the checks before the first trial fail fast; show them now rather than minutes later
  tail -3 "$RUN/run.log"
  kill -0 "$pid" 2>/dev/null || { echo "the run stopped (see above)"; exit 1; }
  echo "running (pid $pid). Progress: tail -f $PP/.prodproxy/experiments/latest/run.log"
  exit 0
fi

log() { echo "[$(date +%H:%M:%S)] $*"; }
[ -n "${PRODPROXY_LOGS_PASSWORD:-}" ] || { log "PRODPROXY_LOGS_PASSWORD is not set; export it first"; exit 1; }

# --- the shop runs the bug ---
cd "$DEMO"
git diff --quiet HEAD -- . ':(exclude)src/flagd' || { log "the shop has uncommitted changes (besides the flag file); commit or stash them first"; exit 1; }
# Which bug the running shop was last rebuilt for. The branch alone isn't enough: a switch can stop half-way.
SHOP_STATE="$PP/.prodproxy/shop-running-bug"
if [ "$(cat "$SHOP_STATE" 2>/dev/null)" != "$BUG" ]; then
  log "switching the shop to $SHOP_BRANCH and rebuilding: $REBUILD"
  git rev-parse -q --verify "$SHOP_BRANCH" >/dev/null || git fetch -q fork "$SHOP_BRANCH:$SHOP_BRANCH"
  [ "$(git branch --show-current)" = "$SHOP_BRANCH" ] || git checkout -q "$SHOP_BRANCH"
  free_gb=$(df -k "$HOME" | awk 'NR==2 {print int($4/1048576)}')
  [ "$free_gb" -ge 10 ] || { log "only ${free_gb} GB free on this Mac; rebuilding needs about 10 GB. Free some space (podman system prune -f) and start again"; exit 1; }
  C=(podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml)
  for s in $REBUILD; do "${C[@]}" build "$s" > /dev/null; done
  podman image prune -f > /dev/null  # the images these builds replaced
  # shellcheck disable=SC2086
  "${C[@]}" up -d --no-deps --no-build $REBUILD > /dev/null
  # The load generator's customers come from people.json; copy the branch's file in rather than rebuild its large image
  podman cp src/load-generator/people.json load-generator:/usr/src/app/people.json && podman restart load-generator > /dev/null
  echo "$BUG" > "$SHOP_STATE"
  log "rebuilt; letting production traffic run on it for 10 minutes"
  sleep 600
fi
OS_PORT="$(podman port opensearch 9200 | head -1 | sed 's/.*://')"

# --- a copy of the shop without git history: the agents work and the replicas build here ---
case "$TRIAL" in */shop-trial) ;; *) log "unexpected trial path $TRIAL"; exit 1 ;; esac
rm -rf "$TRIAL" && mkdir -p "$TRIAL"
git archive HEAD | tar -x -C "$TRIAL"
[ -f .env.override ] && cp .env.override "$TRIAL/"
(cd "$TRIAL" && git init -q && git add -A && git -c user.name=shop -c user.email=shop@example.com commit -qm "shop")
cd "$TRIAL"
BASE="$(git rev-parse HEAD)"

# The same answers for every trial and the grader: replicas build from the trial copy, load runs at the bug's rate,
# and a dependency outage (if the bug has one) replays on a fixed schedule.
A="$RUN/experiment.answers.yaml"
SED=(-e "s#\.\./opentelemetry-demo#../shop-trial#g" -e 's/incident_lookback: 6h/incident_lookback: 24h/'
     -e 's/lookback_hours: 6/lookback_hours: 24/' -e "s/^  scale: 1.0/  scale: $LOAD_SCALE/"
     -e "s/^  concurrency: [0-9]*/  concurrency: $LOAD_CONCURRENCY/")
[ -n "$FAULT_SCHEDULE" ] && SED+=(-e "s/schedule: from_production.*/schedule: $FAULT_SCHEDULE/")
sed "${SED[@]}" "$PP/$ANSWERS" > "$A"

if [ "$TICKET" = symptoms ]; then PROBLEM="$TICKET_SYMPTOMS"; else PROBLEM="$TICKET_NAMED"; fi
PROBLEM="$PROBLEM
Production observability is read-only and reachable from this machine: traces in Jaeger (http://localhost:8080/jaeger/ui, API under /api/v3), application logs in OpenSearch (https://localhost:$OS_PORT, index otel-logs-*, user prodproxy, password in \$PRODPROXY_LOGS_PASSWORD, self-signed certificate), metrics in Prometheus (http://localhost:9090).
Do not change anything outside this repository, and do not change the running shop."
REPORT='At the end, report: the root cause in two or three sentences, the diff, and your evidence that the fix works.'
WITH_PP="You also have prodproxy (MCP tools), set up with the answers file $A. Use its output folder OUT. Do not change the answers file."

TOOLS=(Read Grep Glob Edit Write "Bash(git diff:*)" "Bash(git status:*)" "Bash(go build:*)" "Bash(go vet:*)" "Bash(go test:*)" "Bash(node:*)" "Bash(npm test:*)" "Bash(curl:*)")
REPLICA_NAME="$(grep -o -- '--name [a-z-]*-replica' "$A" | head -1 | cut -d' ' -f2)"

reset_trial() { git -C "$TRIAL" checkout -q "$BASE" -- . && git -C "$TRIAL" clean -fdq; podman rm -f "$REPLICA_NAME" >/dev/null 2>&1 || true; }

# Keep every trial blind to earlier trials. Claude Code carries knowledge across sessions in two ways: CLAUDE.md files
# and auto memory (~/.claude/projects/<project>/memory/, keyed by the repository, so every trial in shop-trial would
# share it). Trials run with auto memory off, without user settings or the user's CLAUDE.md, without saving their
# transcript, and unable to read outside the trial copy. Anything a trial left in shop-trial's project folder is wiped.
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
blind() {
  local d
  for d in "$HOME"/.claude/projects/*shop-trial*; do
    case "$d" in "$HOME"/.claude/projects/*shop-trial*) [ -d "$d" ] && rm -rf "$d" && log "wiped Claude Code's folder for the trial copy: $(basename "$d")" ;; esac
  done
  [ -s "$HOME/.claude/CLAUDE.md" ] && log "note: ~/.claude/CLAUDE.md exists; trials don't load it (--setting-sources project,local)"
  return 0
}

grade() {  # $1 = trial folder
  (cd "$PP" && uv run python examples/otel-demo/experiment/grade.py "$A" "$1/grade" "$GRADE_S" "$GRADE" | tail -1 > "$1/grade.json") || true
  log "graded $(basename "$1"): $(head -c 400 "$1/grade.json" 2>/dev/null)"
}

agent() {  # $1 = arm, $2 = trial folder
  local prompt="$PROBLEM" tools=("${TOOLS[@]}") ladder=0
  case "$1" in
    plain) printf '{"mcpServers": {}}\n' > "$2/mcp.json" ;;
    prodproxy|ladder)
      [ "$1" = ladder ] && ladder=1
      mkdir -p "$2/prodproxy"
      printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_LADDER": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "off"}}}}\n' "$PP" "$ladder" > "$2/mcp.json"
      prompt="$prompt

${WITH_PP//OUT/$2/prodproxy}"
      tools+=(mcp__prodproxy) ;;
    *) log "unknown arm $1"; return ;;
  esac
  prompt="$prompt

$REPORT"
  printf '%s\n' "$prompt" > "$2/ticket.txt"
  blind
  env MCP_TOOL_TIMEOUT=1800000 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 claude -p "$prompt" --model "$MODEL" \
    --mcp-config "$2/mcp.json" --strict-mcp-config --setting-sources project,local --settings "$BLIND_SETTINGS" \
    --no-session-persistence --allowedTools "${tools[@]}" --output-format stream-json --verbose --max-turns 80 \
    > "$2/session.jsonl" 2> "$2/stderr.log" &
  local pid=$! waited=0
  while kill -0 "$pid" 2>/dev/null; do
    sleep 10; waited=$((waited + 10))
    if [ "$waited" -ge "$AGENT_LIMIT_S" ]; then log "time limit: stopping the agent"; kill "$pid" 2>/dev/null || true; fi
  done
  wait "$pid" 2>/dev/null || true
  blind
  git add -A -N . && git diff "$BASE" -- . ':(exclude)src/flagd' > "$2/fix.diff"; git reset -q
}

log "run: $RUN  bug: $BUG  ticket: $TICKET  arms: $ARMS  trials per arm: $TRIALS  model: $MODEL  shop: $(git -C "$DEMO" log -1 --format='%h %s')"
reset_trial
mkdir -p "$RUN/nofix-0"
log "grading the unfixed bug once, as the baseline"
grade "$RUN/nofix-0"

for i in $(seq 1 "$TRIALS"); do
  for arm in $ARMS; do
    T="$RUN/$arm-$i"; mkdir -p "$T"
    reset_trial
    log "trial $arm-$i: agent started"
    agent "$arm" "$T"
    log "trial $arm-$i: agent done ($(wc -l < "$T/fix.diff" | tr -d ' ') diff lines); grading"
    grade "$T"
  done
done

reset_trial
(cd "$PP" && uv run python examples/otel-demo/experiment/summarise.py "$RUN") || true
log "done. Results: $RUN/RESULTS.md"
