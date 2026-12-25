#!/usr/bin/env bash
# The accounts API (node-postgres #2112), with and without prodproxy: plain Claude Code and Claude Code with prodproxy
# each get a blind copy of the service and the same short ticket, at the same time. Meanwhile the original runs as
# "production" behind a load balancer that forgets connections idle for more than IDLE_S seconds, with traffic in
# bursts and quiet spells, so requests after a quiet spell fail with "Connection terminated unexpectedly". A judge the
# agents never see then scores the original and both arms' versions.
#
#   bash examples/pgidle/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/pgidle-experiments/latest/run.log
#
# PostgreSQL: the Astronomy Shop's image (postgres:19.0) in Podman or Docker if it is already there (no download),
# else a native PostgreSQL (pg_ctl on PATH), else the run stops and says what to install.
# Settings (environment): EXP (~/pgidle-exp), MODEL (claude-opus-5-5), WARMUP_S (1200), AGENT_LIMIT_S (4500),
# ARMS ("plain prodproxy"; also stated: prodproxy without production's signals), IDLE_S (120), GAP_S (160),
# SIGNALS_FROM (a run folder whose recorded production to reuse), PG_IMAGE (postgres:19.0), PG_PORT (5545),
# PG_EXTERNAL (1: use a PostgreSQL already running on PG_PORT, with psql on PATH), JUDGE_CYCLES (2).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/pgidle/service"
EXP="${EXP:-$HOME/pgidle-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-1200}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
IDLE_S="${IDLE_S:-120}"
GAP_S="${GAP_S:-160}"
JUDGE_CYCLES="${JUDGE_CYCLES:-2}"
PG_IMAGE="${PG_IMAGE:-postgres:19.0}"
PG_PORT="${PG_PORT:-5545}"
PG_CONTAINER=pgidle-db
LB_PORT=5560
SCENARIO=pgidle-2112
EXPS="$PP/.prodproxy/pgidle-experiments"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/pgidle/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-idle"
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

RUN="${RUN:-$EXPS/$(date +%Y%m%d-%H%M)-idle}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="$EXP/signals"
PROD_PIDS=()
PG_MODE=""
cleanup() {
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in 8081 8082 8087 8088 8089 8090 8095 $LB_PORT 5561 5562 5563 5590; do
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done
  done
}
stop_pg() {
  case "$PG_MODE" in
    container) "$CTR" rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true ;;
    native) pg_ctl -D "$EXP/pgdata" -m fast stop >/dev/null 2>&1 || true ;;
  esac
}
trap 'cleanup; stop_pg' EXIT

# --- checks ---
for c in claude node npm python3 uv rsync lsof git curl; do command -v "$c" >/dev/null || fail "$c is not installed"; done
for port in 8081 8082 8087 8088 8089 8090 8095 $LB_PORT 5561 5562 5563 5590 $([ -n "${PG_EXTERNAL:-}" ] || echo "$PG_PORT"); do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"

# --- PostgreSQL: reuse what is on this machine, download nothing ---
CTR=""
if [ -n "${PG_EXTERNAL:-}" ]; then
  PG_MODE=external
  export PSQL="psql -h 127.0.0.1 -p $PG_PORT"
  PSQL_TOOL="Bash(psql:*)"
else
  for c in podman docker; do command -v "$c" >/dev/null && "$c" image inspect "$PG_IMAGE" >/dev/null 2>&1 && { CTR="$c"; break; }; done
  if [ -n "$CTR" ]; then
    PG_MODE=container
    "$CTR" rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
    "$CTR" run -d --name "$PG_CONTAINER" -p "127.0.0.1:$PG_PORT:5432" -e POSTGRES_HOST_AUTH_METHOD=trust "$PG_IMAGE" >/dev/null \
      || fail "could not start $PG_IMAGE in $CTR (is the $CTR machine running? podman machine start)"
    export PSQL="$CTR exec -i $PG_CONTAINER psql"
    PSQL_TOOL="Bash($CTR exec -i $PG_CONTAINER psql:*)"
  elif command -v pg_ctl >/dev/null && command -v initdb >/dev/null; then
    PG_MODE=native
    rm -rf "$EXP/pgdata"; mkdir -p "$EXP"
    initdb -D "$EXP/pgdata" -U postgres -A trust >/dev/null || fail "initdb failed"
    pg_ctl -D "$EXP/pgdata" -l "$EXP/pg.log" -o "-p $PG_PORT -k $EXP -h 127.0.0.1" start >/dev/null || fail "PostgreSQL did not start; see $EXP/pg.log"
    export PSQL="psql -h 127.0.0.1 -p $PG_PORT"
    PSQL_TOOL="Bash(psql:*)"
  else
    fail "no PostgreSQL here. Either pull the Astronomy Shop's image (podman pull $PG_IMAGE) or install it natively (brew install postgresql@17), then run this again"
  fi
fi
export PGUSER=postgres PGPORT="$PG_PORT" PGHOST=127.0.0.1
for _ in $(seq 30); do $PSQL -U postgres -d postgres -tAc "select 1" >/dev/null 2>&1 && break; sleep 1; done
$PSQL -U postgres -d postgres -tAc "select 1" >/dev/null 2>&1 || fail "PostgreSQL is not answering"
log "run: $RUN  model: $MODEL  arms: $ARMS  PostgreSQL: $PG_MODE ($($PSQL -U postgres -d postgres -tAc 'show server_version'))"

newdb() {  # $1 = database name
  $PSQL -U postgres -d postgres -qc "DROP DATABASE IF EXISTS $1" >/dev/null
  $PSQL -U postgres -d postgres -qc "CREATE DATABASE $1" >/dev/null
  $PSQL -U postgres -d "$1" -qc "CREATE TABLE accounts (id int primary key, balance int); INSERT INTO accounts SELECT g, (random()*10000)::int FROM generate_series(1, 1000) g" >/dev/null
}
configure() {  # $1 = copy, $2 = API port, $3 = database: the copy's own defaults, so arms never collide
  sed -i.bak -e "s/process.env.PORT || 8071/process.env.PORT || $2/" -e "s/PGPORT || 5432/PGPORT || $PG_PORT/" \
    -e "s/PGDATABASE || 'accounts'/PGDATABASE || '$3'/" "$1/server.js"
  rm -f "$1"/*.bak
}
port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; stated) echo 8087 ;; plainmem) echo 8088 ;; pmem) echo 8089 ;; *) fail "unknown arm $1" ;; esac; }
fport_of() { case "$1" in prodproxy) echo 5561 ;; pmem) echo 5562 ;; stated) echo 5563 ;; esac; }

# --- blind copies: no git history, no node_modules ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude node_modules --exclude .git "$SRC/" "$EXP/original/"
for d in prod $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$EXP/original" "$EXP/$d"; done
configure "$EXP/prod" 8090 accounts_prod
newdb accounts_prod
for a in $ARMS; do
  configure "$EXP/trial-$a" "$(port_of "$a")" "accounts_$a"
  newdb "accounts_$a"
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "accounts API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s " "$a" "$(port_of "$a")"; done))"

if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  cp "$REC/requests.jsonl" "$REC/server.log" "$SIG/"
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") lines)"
else
  # --- production: the original behind the load balancer, traffic in bursts with quiet spells ---
  (cd "$EXP/prod" && npm ci --silent --no-audit --no-fund > "$SIG/install.log" 2>&1) || { tail "$SIG/install.log"; fail "production npm ci failed"; }
  python3 "$PP/examples/pgidle/lb.py" "$LB_PORT" "127.0.0.1:$PG_PORT" "$IDLE_S" "$SIG/lb-resets" > "$SIG/lb.log" 2>&1 &
  PROD_PIDS+=($!)
  (cd "$EXP/prod" && exec env PGPORT="$LB_PORT" PGDATABASE=accounts_prod node server.js) >> "$SIG/server.log" 2>&1 &
  PROD_PIDS+=($!)
  sleep 3
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  ACCOUNTS_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" BURST_S=20 GAP_S="$GAP_S" BURST_RPS=20 CONCURRENCY=5 \
    python3 "$PP/examples/pgidle/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 50 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up; warming up for ${WARMUP_S}s (load balancer idle timeout ${IDLE_S}s, quiet spells ${GAP_S}s)"
  sleep "$WARMUP_S"
  log "production after warm-up: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed, load-balancer resets $(cat "$SIG/lb-resets" 2>/dev/null || echo 0)"
  mkdir -p "$RUN/production"
  cp "$SIG/requests.jsonl" "$SIG/server.log" "$RUN/production/"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
  # The recording is taken: stop production, so nothing the agents run can reach it.
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  PROD_PIDS=()
  log "production stopped; the agents work from its recording"
fi

# --- the agents ---
TICKET="Users of the accounts API sometimes get a 500 error, \"Connection terminated unexpectedly\", mostly right after a quiet spell. Most requests are fine, and we can't make it happen locally. In production the database is reached through our cloud provider's TCP load balancer. Find out what's going on and fix it, without making requests slower.
The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own port. psql: $PSQL -U postgres -d <database>. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(npm:*)" "Bash(node:*)" "Bash(npx:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)" "$PSQL_TOOL")
blind() { for d in "$HOME"/.claude/projects/*pgidle-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = prodproxy ] || [ "$arm" = pmem ] || [ "$arm" = stated ]; then
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/pgidle"
    cp "$PP/examples/pgidle/workload.py" "$EXP/harness/examples/pgidle/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__FAULTPORT__#$(fport_of "$arm")#g; s#__PORT__#$(port_of "$arm")#g; s#__PGPORT__#$PG_PORT#g; s#__IDLE_S__#$IDLE_S#g; s#__DB__#accounts_$arm#g" \
      "$PP/examples/pgidle/pgidle.answers.yaml" > "$T/.prodproxy/answers.yaml"
    if [ "$arm" = stated ]; then  # no production signals: the team's description only; the idle timeout isn't known
      uv --directory "$PP" run -q python - "$T/.prodproxy/answers.yaml" <<'PY'
import sys, yaml
p = sys.argv[1]
a = yaml.safe_load(open(p))
for k in ("logs", "app_logs"):
    a.pop(k, None)
a["logs"] = {"mode": "stated", "rate_rps": 20,
             "symptoms": "Some requests fail with 500 'Connection terminated unexpectedly', mostly right after a quiet spell."}
a["service"]["dependencies"] = ["PostgreSQL, reached in production through a cloud TCP load balancer (settings not known); locally the database is reached directly"]
a["replica"].pop("faults", None)
a["load"] = {"rps": 20, "concurrency": 5}
open(p, "w").write("# prodproxy with stated facts only: no production signals are read.\n" + yaml.safe_dump(a, sort_keys=False))
PY
    fi
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "pgidle", "PGUSER": "postgres", "PGHOST": "127.0.0.1"}}}}\n' \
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
  (cd "$T" && env "${memenv[@]}" MCP_TOOL_TIMEOUT=1800000 PGUSER=postgres claude -p "$prompt" --model "$MODEL" \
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
  (cd "$T" && git add -A -N . && git diff -- . ':(exclude).prodproxy' ':(exclude).scratch' ':(exclude).home' ':(exclude).knowledge' ':(exclude).automem' ':(exclude)node_modules' > "$OUT/fix.diff"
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

log "production at the end: $(wc -l < "$SIG/requests.jsonl") requests, load-balancer resets $(cat "$SIG/lb-resets" 2>/dev/null || echo 0)"
cleanup
PROD_PIDS=()
sleep 3

# --- the judge: same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$SRC")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/pgidle/judge.py" --out "$RUN/judge" --idle "$IDLE_S" --gap "$((IDLE_S + 30))" --cycles "$JUDGE_CYCLES" "${VERSIONS[@]}" \
  || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Accounts API (node-postgres #2112): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
