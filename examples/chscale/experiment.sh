#!/usr/bin/env bash
# The events API (Go, clickhouse-go; clickhouse-go #1464, "Intermittent EOF"), with and without prodproxy: plain Claude
# Code and Claude Code with prodproxy each get a blind copy of the service and the same short ticket, at the same time.
# Meanwhile the original runs as "production" against ClickHouse behind a managed proxy layer (scaleproxy.py) that
# scales every few minutes: open connections are drained without being closed, so requests on them fail with EOF or
# hang. Locally ClickHouse is reached directly and nothing fails. A judge the agents never see then scores the
# original and both arms' versions.
#
#   bash examples/chscale/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/chscale-experiments/latest/run.log
#
# Needs go and clickhouse on PATH.
# Settings (environment): EXP (~/chscale-exp), MODEL (claude-opus-5-5), WARMUP_S (420), SCALE_EVERY_S (120),
# FIRST_SCALE_S (150), AGENT_LIMIT_S (4500), ARMS ("plain prodproxy"), SIGNALS_FROM (a run folder whose recorded
# production to reuse).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/chscale/service"
EXP="${EXP:-$HOME/chscale-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-420}"
SCALE_EVERY_S="${SCALE_EVERY_S:-120}"
FIRST_SCALE_S="${FIRST_SCALE_S:-150}"
CH_PORT=9400
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
SCENARIO=chscale-1464
EXPS="$PP/.prodproxy/chscale-experiments"
PORTS="8081 8082 8088 8089 8090 8097 9400 8400 9440 9441 9442 9540 9541 9542 9490 9590"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/chscale/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-scale"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$EXPS/latest"
  RUN="$RUN" nohup caffeinate -i -s bash "$0" --foreground > "$RUN/run.log" 2>&1 &
  pid=$!
  sleep 60
  tail -8 "$RUN/run.log"
  kill -0 "$pid" 2>/dev/null || { echo "the run stopped (see above)"; exit 1; }
  echo "running (pid $pid). Progress: tail -f $EXPS/latest/run.log"
  exit 0
fi

RUN="${RUN:-$EXPS/$(date +%Y%m%d-%H%M)-failover}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="$EXP/signals"
PROD_PIDS=()
DEV_PIDS=()
cleanup() {
  for p in "${PROD_PIDS[@]:-}" "${DEV_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in $PORTS; do
    case "$port" in 9400|8400) continue ;; esac  # ClickHouse stays up for the judge; stop_ch stops it at exit
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done
  done
}
stop_ch() { [ -n "${CH_PID:-}" ] && kill "$CH_PID" 2>/dev/null || true; }
trap 'cleanup; stop_ch' EXIT

# --- checks ---
for c in claude node npm python3 uv rsync lsof git curl; do command -v "$c" >/dev/null || fail "$c is not installed"; done
command -v go >/dev/null || fail "go is not installed"
command -v clickhouse >/dev/null || fail "clickhouse is not installed (curl https://clickhouse.com/ | sh)"
for port in $PORTS; do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"
# --- ClickHouse: one server for the run; production, each arm and the judge get their own database ---
rm -rf "$EXP/chdata"; mkdir -p "$EXP/chdata"
(cd "$EXP/chdata" && exec clickhouse server -- --tcp_port=$CH_PORT --http_port=8400 --path="$EXP/chdata/" --listen_host=127.0.0.1 \
  --logger.level=warning --logger.log="$EXP/chdata/server.log" --logger.errorlog="$EXP/chdata/error.log") > "$EXP/chdata/stdout.log" 2>&1 &
CH_PID=$!
for _ in $(seq 60); do clickhouse client --port $CH_PORT -q "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
clickhouse client --port $CH_PORT -q "SELECT 1" >/dev/null 2>&1 || { tail "$EXP/chdata/error.log"; fail "ClickHouse did not start"; }
export CH=clickhouse CH_PORT
newdb() {  # $1 = database
  clickhouse client --port $CH_PORT -q "DROP DATABASE IF EXISTS $1"
  clickhouse client --port $CH_PORT -q "CREATE DATABASE $1"
  clickhouse client --port $CH_PORT --database "$1" -q "CREATE TABLE page_views (site_id UInt32, ts DateTime) ENGINE = MergeTree ORDER BY (site_id, ts)"
  clickhouse client --port $CH_PORT --database "$1" -q "INSERT INTO page_views SELECT 1 + number % 200, now() - number % 86000 FROM numbers(200000)"
}
(cd "$SRC" && go mod verify >/dev/null 2>&1) || fail "go mod verify failed in $SRC (go.sum is checked in)"
log "run: $RUN  model: $MODEL  arms: $ARMS  ClickHouse: $(clickhouse client --port $CH_PORT -q 'SELECT version()')  $(go version | awk '{print $3}')"

port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; plainmem) echo 8088 ;; pmem) echo 8089 ;; *) fail "unknown arm $1 (plain, prodproxy, plainmem, pmem)" ;; esac; }
px_of() { case "$1" in prodproxy) echo 9441 ;; pmem) echo 9442 ;; esac; }
configure() {  # $1 = copy, $2 = API port, $3 = its database: the copy's own defaults, so arms never collide
  sed -i.bak -e "s/env(\"PORT\", \"8074\")/env(\"PORT\", \"$2\")/" -e "s/env(\"CH_PORT\", \"9000\")/env(\"CH_PORT\", \"$CH_PORT\")/" \
    -e "s/env(\"CH_DATABASE\", \"events\")/env(\"CH_DATABASE\", \"$3\")/" "$1/main.go"
  rm -f "$1"/*.bak
}

# --- blind copies: no git history, no node_modules ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude .git --exclude events-api "$SRC/" "$EXP/original/"
for d in prod $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$EXP/original" "$EXP/$d"; done
configure "$EXP/prod" 8090 events_prod
newdb events_prod
for a in $ARMS; do
  configure "$EXP/trial-$a" "$(port_of "$a")" "events_$a"
  newdb "events_$a"
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "events API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s " "$a" "$(port_of "$a")"; done); ClickHouse on :$CH_PORT)"

if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log clickhouse-events.jsonl; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  cp "$REC/requests.jsonl" "$REC/server.log" "$REC/clickhouse-events.jsonl" "$SIG/"
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") requests, $(wc -l < "$SIG/clickhouse-events.jsonl") ClickHouse events)"
else
  # --- production: the original against ClickHouse behind the managed proxy layer, which scales every few minutes ---
  (cd "$EXP/prod" && go build -o events-api . > "$SIG/build.log" 2>&1) || { tail "$SIG/build.log"; fail "production go build failed"; }
  python3 "$PP/examples/chscale/scaleproxy.py" --listen 9440 --upstream 127.0.0.1:$CH_PORT --control 9540 \
    --events "$SIG/clickhouse-events.jsonl" --scale-every "$SCALE_EVERY_S" --first-after "$FIRST_SCALE_S" > "$SIG/proxy.out" 2>&1 &
  PROD_PIDS+=($!)
  for _ in $(seq 40); do lsof -nP -t -iTCP:9540 -sTCP:LISTEN >/dev/null 2>&1 && break; sleep 0.5; done
  lsof -nP -t -iTCP:9540 -sTCP:LISTEN >/dev/null 2>&1 || { tail "$SIG/proxy.out"; fail "the proxy stand-in did not start"; }
  (cd "$EXP/prod" && exec env CH_PORT=9440 ./events-api) >> "$SIG/server.log" 2>&1 &
  PROD_PIDS+=($!)
  sleep 3
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  EVENTS_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" RPS=20 CONCURRENCY=8 \
    python3 "$PP/examples/chscale/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 50 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up; warming up for ${WARMUP_S}s (proxy layer scales every ${SCALE_EVERY_S}s, first after ${FIRST_SCALE_S}s)"
  sleep "$WARMUP_S"
  grep -q "Scaling" "$SIG/clickhouse-events.jsonl" || fail "no scaling event ran (see $SIG/proxy.out)"
  log "production after warm-up: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed"
  mkdir -p "$RUN/production"
  cp "$SIG/requests.jsonl" "$SIG/server.log" "$SIG/clickhouse-events.jsonl" "$RUN/production/"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
  # The recording is taken: stop production, so nothing the agents run can reach it.
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  PROD_PIDS=()
  log "production stopped; the agents work from its recording"
fi
[ "$(grep -c 'ERROR' "$SIG/server.log" || true)" -gt 0 ] || fail "production shows no failed requests; the case is not reproduced"

# --- the agents ---
TICKET="In production, every few minutes a handful of requests to the events API fail with 500 errors from ClickHouse (EOF, connection reset), and some hang for many seconds before failing. In between, everything is fine, and locally it never happens. Production uses managed ClickHouse. Find out what's going on and fix it, without making requests slower.
The code is in this folder (Go; go build builds it; see README.md). A ClickHouse for development is running with your database already created and filled; your copy's defaults point at it. clickhouse client --port $CH_PORT --database <database> runs queries. Fix it in the service's own code or go.mod, not in the Go module cache. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(go:*)" "Bash(gofmt:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)"
  "Bash(clickhouse client:*)" "Bash(./events-api:*)")
blind() { for d in "$HOME"/.claude/projects/*chscale-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = prodproxy ] || [ "$arm" = pmem ]; then
    local px; px=$(px_of "$arm")
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/chscale"
    cp "$PP/examples/chscale/workload.py" "$PP/examples/chscale/scaleproxy.py" "$EXP/harness/examples/chscale/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__PORT__#$(port_of "$arm")#g; s#__PX__#$px#g; s#__CTL__#$((px + 100))#g; s#__CHPORT__#$CH_PORT#g; s#__DB__#events_$arm#g" \
      "$PP/examples/chscale/chscale.answers.yaml" > "$T/.prodproxy/answers.yaml"
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "chscale"}}}}\n' \
      "$PP" "$T/.prodproxy/answers.yaml" "$T/.prodproxy/mcp" "$([ "$arm" = pmem ] && echo on || echo off)" "$T/.knowledge" > "$OUT/mcp.json"
    prompt="$prompt

$WITH_PP"
    tools+=(mcp__prodproxy)
  else
    printf '{"mcpServers": {}}\n' > "$OUT/mcp.json"
  fi
  printf '%s\n' "$prompt" > "$OUT/ticket.txt"
  local t0; t0=$(date +%s)
  local settings="$BLIND_SETTINGS" memenv=(CLAUDE_CODE_DISABLE_AUTO_MEMORY=1)
  if is_mem_arm "$arm"; then settings="$(mem_settings "$T")"; memenv=(-u CLAUDE_CODE_DISABLE_AUTO_MEMORY); fi
  (cd "$T" && env "${memenv[@]}" MCP_TOOL_TIMEOUT=1800000 claude -p "$prompt" --model "$MODEL" \
    --mcp-config "$OUT/mcp.json" --strict-mcp-config --setting-sources project,local --settings "$settings" --permission-mode acceptEdits \
    --no-session-persistence --allowedTools "${tools[@]}" --output-format stream-json --verbose --max-turns 250 \
    > "$OUT/session.jsonl" 2> "$OUT/stderr.log") &
  local pid=$! waited=0
  while kill -0 "$pid" 2>/dev/null; do
    sleep 10; waited=$((waited + 10))
    if [ "$waited" -ge "$AGENT_LIMIT_S" ]; then log "$arm: time limit, stopping the agent"; pkill -P "$pid" 2>/dev/null || true; kill "$pid" 2>/dev/null || true; fi
  done
  wait "$pid" 2>/dev/null || true
  echo $(( $(date +%s) - t0 )) > "$OUT/seconds"
  (cd "$T" && git add -A -N . && git diff -- . ':(exclude).prodproxy' ':(exclude).scratch' ':(exclude).home' ':(exclude).knowledge' ':(exclude).automem' ':(exclude)events-api' > "$OUT/fix.diff"
   cp "$OUT/fix.diff" "$OUT/source.diff"; git reset -q)
  [ -f "$T/.prodproxy/mcp/CONTEXT.md" ] && cp "$T/.prodproxy/mcp/CONTEXT.md" "$OUT/CONTEXT.md"
  if is_mem_arm "$arm"; then mem_collect "$arm" "$T" "$OUT"; fi
  log "$arm: done in $(cat "$OUT/seconds")s, $(wc -l < "$OUT/fix.diff" | tr -d ' ') diff lines"
}

blind
log "agents started: $ARMS (time limit ${AGENT_LIMIT_S}s each)"
APIDS=()
for arm in $ARMS; do agent "$arm" & APIDS+=($!); sleep 2; done
sleep 60
for arm in $ARMS; do
  [ -s "$RUN/$arm/session.jsonl" ] || { tail -5 "$RUN/$arm/stderr.log"; fail "$arm: the agent wrote nothing in its first minute"; }
done
log "agents are working; first minute ok"
for p in "${APIDS[@]}"; do wait "$p" || true; done
blind

log "production at the end: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed"
cleanup
PROD_PIDS=()
sleep 3

# --- the judge: same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$SRC")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/chscale/judge.py" --out "$RUN/judge" "${VERSIONS[@]}" \
  || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Events API (clickhouse-go, managed ClickHouse scaling): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
