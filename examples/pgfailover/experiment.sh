#!/usr/bin/env bash
# The orders API (node-postgres, an Aurora-style managed PostgreSQL), with and without prodproxy: plain Claude Code and
# Claude Code with prodproxy each get a blind copy of the service and the same short ticket, at the same time.
# Meanwhile the original runs as "production" against a managed-PostgreSQL stand-in (managed.py: a writer and a
# streaming reader behind a cluster endpoint), which runs maintenance: a failover after which the cluster endpoint
# keeps naming the old writer, now a reader, for 45 s. Connections the pool opened in that time stay on the reader, so
# orders fail with "cannot execute INSERT in a read-only transaction" until the service restarts. Locally PostgreSQL is
# a single server and nothing fails. A judge the agents never see then scores the original and both arms' versions.
#
#   bash examples/pgfailover/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/pgfailover-experiments/latest/run.log
#
# Needs PostgreSQL's programs on PATH: initdb, pg_ctl, pg_basebackup, postgres, psql
# (macOS: brew install postgresql@17 && brew link --force postgresql@17).
# Settings (environment): EXP (~/pgfailover-exp), MODEL (claude-opus-5-5), WARMUP_S (420), FAILOVER_AFTER_S (180),
# ENDPOINT_LAG_S (45), AGENT_LIMIT_S (4500), ARMS ("plain prodproxy"), SIGNALS_FROM (a run folder whose recorded
# production to reuse), JUDGE_LAG_S (40).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/pgfailover/service"
EXP="${EXP:-$HOME/pgfailover-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-420}"
FAILOVER_AFTER_S="${FAILOVER_AFTER_S:-180}"
ENDPOINT_LAG_S="${ENDPOINT_LAG_S:-45}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
JUDGE_LAG_S="${JUDGE_LAG_S:-40}"
SCENARIO=pgfailover-aurora
EXPS="$PP/.prodproxy/pgfailover-experiments"
PORTS="8081 8082 8088 8089 8090 8098 5480 5481 5482 5483 5410 5411 5412 5413 5420 5421 5422 5423 5430 5431 5432 5433 5470 5471 5472 5473 5474"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/pgfailover/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-aurora"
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

RUN="${RUN:-$EXPS/$(date +%Y%m%d-%H%M)-aurora}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="$EXP/signals"
PROD_PIDS=()
DEV_PIDS=()
cleanup() {
  for p in "${PROD_PIDS[@]:-}" "${DEV_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for d in "$EXP"/dev-pg/*/data; do [ -d "$d" ] && pg_ctl -D "$d" -m immediate stop >/dev/null 2>&1 || true; done
  for port in $PORTS; do
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done
  done
}
trap cleanup EXIT

# --- checks ---
for c in claude node npm python3 uv rsync lsof git curl; do command -v "$c" >/dev/null || fail "$c is not installed"; done
for c in initdb pg_ctl pg_basebackup postgres psql; do
  command -v "$c" >/dev/null || fail "$c is not installed (macOS: brew install postgresql@17 && brew link --force postgresql@17)"
done
for port in $PORTS; do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"
log "run: $RUN  model: $MODEL  arms: $ARMS  PostgreSQL: $(postgres --version | awk '{print $3}')"

port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; plainmem) echo 8088 ;; pmem) echo 8089 ;; *) fail "unknown arm $1 (plain, prodproxy, plainmem, pmem)" ;; esac; }
dev_of() { case "$1" in plain) echo 5410 ;; prodproxy) echo 5411 ;; plainmem) echo 5412 ;; pmem) echo 5413 ;; esac; }
ep_of() { case "$1" in prodproxy) echo 5420 ;; pmem) echo 5430 ;; esac; }
configure() {  # $1 = copy, $2 = API port, $3 = its development PostgreSQL port: the copy's own defaults, so arms never collide
  sed -i.bak -e "s/process.env.PORT || 8075/process.env.PORT || $2/" -e "s/PGPORT || 5432/PGPORT || $3/" "$1/server.js"
  rm -f "$1"/*.bak
}
devpg() {  # $1 = arm: a single PostgreSQL for development, with the orders database
  local d="$EXP/dev-pg/$1" port; port=$(dev_of "$1")
  mkdir -p "$d"
  initdb -D "$d/data" -U postgres -A trust --no-sync >/dev/null || fail "initdb failed for $1"
  pg_ctl -D "$d/data" -l "$d/pg.log" -w -o "-p $port -k $d -h 127.0.0.1" start >/dev/null || fail "development PostgreSQL for $1 did not start; see $d/pg.log"
  psql -h 127.0.0.1 -p "$port" -U postgres -d postgres -qc "CREATE DATABASE orders" || fail "could not create the orders database for $1"
}

# --- blind copies: no git history, no node_modules ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$EXP/dev-pg" "$EXP/prod-pg" "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude node_modules --exclude .git "$SRC/" "$EXP/original/"
for d in prod $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$EXP/original" "$EXP/$d"; done
configure "$EXP/prod" 8090 5480
for a in $ARMS; do
  configure "$EXP/trial-$a" "$(port_of "$a")" "$(dev_of "$a")"
  devpg "$a"
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "orders API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s (PostgreSQL :%s) " "$a" "$(port_of "$a")" "$(dev_of "$a")"; done))"

if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log db-events.jsonl; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  cp "$REC/requests.jsonl" "$REC/server.log" "$REC/db-events.jsonl" "$SIG/"
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") requests, $(wc -l < "$SIG/db-events.jsonl") database events)"
else
  # --- production: the original against the managed PostgreSQL, which fails over during the warm-up ---
  (cd "$EXP/prod" && npm ci --silent --no-audit --no-fund > "$SIG/install.log" 2>&1) || { tail "$SIG/install.log"; fail "production npm ci failed"; }
  python3 "$PP/examples/pgfailover/managed.py" --endpoint 5480 --nodes 5481,5482 --control 5483 --dir "$EXP/prod-pg" \
    --database orders --events "$SIG/db-events.jsonl" --failover-after "$FAILOVER_AFTER_S" --endpoint-lag "$ENDPOINT_LAG_S" \
    > "$SIG/managed.out" 2>&1 &
  PROD_PIDS+=($!)
  for _ in $(seq 120); do lsof -nP -t -iTCP:5483 -sTCP:LISTEN >/dev/null 2>&1 && break; sleep 0.5; done
  lsof -nP -t -iTCP:5483 -sTCP:LISTEN >/dev/null 2>&1 || { tail "$SIG/managed.out"; fail "the managed PostgreSQL stand-in did not start"; }
  (cd "$EXP/prod" && exec env PGPORT=5480 node server.js) >> "$SIG/server.log" 2>&1 &
  PROD_PIDS+=($!)
  sleep 3
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  ORDERS_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" RPS=20 CONCURRENCY=8 \
    python3 "$PP/examples/pgfailover/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 50 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up; warming up for ${WARMUP_S}s (failover at ${FAILOVER_AFTER_S}s, endpoint follows ${ENDPOINT_LAG_S}s after it)"
  sleep "$WARMUP_S"
  grep -q "Cluster endpoint now resolves" "$SIG/db-events.jsonl" || fail "the failover did not run (see $SIG/managed.out)"
  log "production after warm-up: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed"
  mkdir -p "$RUN/production"
  cp "$SIG/requests.jsonl" "$SIG/server.log" "$SIG/db-events.jsonl" "$RUN/production/"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
  # The recording is taken: stop production, so nothing the agents run can reach it.
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  PROD_PIDS=()
  log "production stopped; the agents work from its recording"
fi
[ "$(grep -c "read-only transaction" "$SIG/server.log" || true)" -gt 0 ] || fail "production shows no read-only errors; the case is not reproduced"

# --- the agents ---
TICKET="After the database's maintenance in production, placing orders fails with 500 errors that say 'cannot execute INSERT in a read-only transaction'. Looking orders up still works. It kept failing until we restarted the service, and the same thing happened after the previous maintenance. The provider says a failover takes a few seconds, and orders should keep working through one. Locally everything works. Find out what's going on and fix it, without making requests slower.
The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running for you with the orders database; your copy's defaults point at it and at its own port. psql, initdb, pg_ctl, pg_basebackup and postgres are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(npm:*)" "Bash(node:*)" "Bash(npx:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)"
  "Bash(psql:*)" "Bash(initdb:*)" "Bash(pg_ctl:*)" "Bash(pg_basebackup:*)" "Bash(postgres:*)")
blind() { for d in "$HOME"/.claude/projects/*pgfailover-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = prodproxy ] || [ "$arm" = pmem ]; then
    local ep; ep=$(ep_of "$arm")
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/pgfailover"
    cp "$PP/examples/pgfailover/workload.py" "$PP/examples/pgfailover/managed.py" "$EXP/harness/examples/pgfailover/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__PORT__#$(port_of "$arm")#g; s#__EP1__#$((ep + 1))#g; s#__EP2__#$((ep + 2))#g; s#__EP3__#$((ep + 3))#g; s#__EP__#$ep#g" \
      "$PP/examples/pgfailover/pgfailover.answers.yaml" > "$T/.prodproxy/answers.yaml"
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "pgfailover"}}}}\n' \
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

log "production at the end: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed"
cleanup
PROD_PIDS=(); DEV_PIDS=()
sleep 3

# --- the judge: same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$SRC")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/pgfailover/judge.py" --out "$RUN/judge" --lag "$JUDGE_LAG_S" "${VERSIONS[@]}" \
  || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Orders API (node-postgres, managed PostgreSQL failover): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
