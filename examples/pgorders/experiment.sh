#!/usr/bin/env bash
# The orders API (node-postgres #3884), with and without prodproxy: plain Claude Code and Claude Code with prodproxy
# each get a blind copy of the service and the same short ticket, at the same time. Meanwhile the original runs as
# "production": the warehouse API answers in 1.25 s, so orders that time out on the inventory sync's locks get
# committed anyway. A judge the agents never see then scores the original and both arms' versions.
#
#   bash examples/pgorders/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/pgorders-experiments/latest/run.log
#
# PostgreSQL: the Astronomy Shop's image (postgres:19.0) in Podman or Docker if it is already there (no download),
# else a native PostgreSQL (pg_ctl on PATH), else the run stops and says what to install.
# Settings (environment): EXP (~/pgorders-exp), MODEL (claude-opus-5-5), WARMUP_S (600), AGENT_LIMIT_S (4500),
# ARMS ("plain prodproxy"; also memory, and stated: prodproxy with stated facts only), JUDGE_SECONDS (40), PROD_WAREHOUSE_MS (1250), SIGNALS_FROM (a run folder whose recorded
# production to reuse), PG_IMAGE (postgres:19.0), PG_PORT (5544), PG_EXTERNAL (1: use a PostgreSQL already running on
# PG_PORT, with psql on PATH).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/pgorders/service"
EXP="${EXP:-$HOME/pgorders-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-600}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
JUDGE_SECONDS="${JUDGE_SECONDS:-40}"
PROD_WAREHOUSE_MS="${PROD_WAREHOUSE_MS:-1250}"
PG_IMAGE="${PG_IMAGE:-postgres:19.0}"
PG_PORT="${PG_PORT:-5544}"
PG_CONTAINER=pgorders-db
LIB=0; [ "${SCENARIO:-}" = "phantom-library" ] && LIB=1
NODE_POSTGRES_SHA=2a5850fb0db18f5e40a642bbb4a4743de412ab54  # node-postgres master on 22 Dec 2026 (pg 8.23.1)
SCENARIO=pgorders-phantom  # the recorded production is the same in both modes
VSCEN="$SCENARIO$([ "$LIB" = 1 ] && echo -library || true)"
EXPS="$PP/.prodproxy/pgorders-experiments"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/pgorders/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-phantom"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$EXPS/latest"
  RUN="$RUN" nohup caffeinate -i -s bash "$0" --foreground > "$RUN/run.log" 2>&1 &
  pid=$!
  sleep 60  # the checks, PostgreSQL, the installs and production's first orders fail fast: show them now
  tail -8 "$RUN/run.log"
  kill -0 "$pid" 2>/dev/null || { echo "the run stopped (see above)"; exit 1; }
  echo "running (pid $pid). Progress: tail -f $EXPS/latest/run.log"
  exit 0
fi

RUN="${RUN:-$EXPS/$(date +%Y%m%d-%H%M)-phantom}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="$EXP/signals"
PROD_PIDS=()
PG_MODE=""
cleanup() {
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in 8081 8082 8083 8084 8085 8086 8087 8088 8090 8091 8097 8098 8099 8100 9464; do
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
for port in 8081 8082 8083 8084 8085 8086 8087 8088 8090 8091 8095 8096 8097 8098 8099 8100 9464 $([ -n "${PG_EXTERNAL:-}" ] || echo "$PG_PORT"); do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"

# --- PostgreSQL: reuse what is on this machine, download nothing ---
CTR=""
if [ -n "${PG_EXTERNAL:-}" ]; then  # a PostgreSQL already running on PG_PORT, with psql on PATH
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
  fail "no PostgreSQL here. Either pull the Astronomy Shop's image (podman pull $PG_IMAGE, a few hundred MB) or install it natively (brew install postgresql@17), then run this again"
fi
fi
export PGUSER=postgres PGPORT="$PG_PORT" PGHOST=127.0.0.1
for _ in $(seq 30); do $PSQL -U postgres -d postgres -tAc "select 1" >/dev/null 2>&1 && break; sleep 1; done
$PSQL -U postgres -d postgres -tAc "select 1" >/dev/null 2>&1 || fail "PostgreSQL is not answering"
log "run: $RUN  model: $MODEL  arms: $ARMS  PostgreSQL: $PG_MODE ($($PSQL -U postgres -d postgres -tAc 'show server_version'))"

newdb() {  # $1 = database name, $2 = a copy of the service (for its schema)
  $PSQL -U postgres -d postgres -qc "DROP DATABASE IF EXISTS $1" >/dev/null
  $PSQL -U postgres -d postgres -qc "CREATE DATABASE $1" >/dev/null
  $PSQL -U postgres -d "$1" -q < "$2/schema.sql"
  $PSQL -U postgres -d "$1" -qc "INSERT INTO inventory SELECT 'sku-'||g, 1000000000 FROM generate_series(0,19) g" >/dev/null
}
configure() {  # $1 = copy, $2 = API port, $3 = warehouse port, $4 = database: the copy's own defaults, so arms never collide
  sed -i.bak -e "s/process.env.PORT || 8070/process.env.PORT || $2/" "$1/server.js"
  sed -i.bak -e "s/WAREHOUSE_PORT || 8079/WAREHOUSE_PORT || $3/" "$1/warehouse.js"
  sed -i.bak -e "s#WAREHOUSE_URL || 'http://127.0.0.1:8079'#WAREHOUSE_URL || 'http://127.0.0.1:$3'#" "$1/sync.js"
  sed -i.bak -e "s/PGDATABASE || 'orders'/PGDATABASE || '$4'/" -e "s/PGPORT || 5432/PGPORT || $PG_PORT/" "$1/db.js"
  rm -f "$1"/*.bak
}
port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; memory) echo 8085 ;; stated) echo 8087 ;; plainmem) echo 8097 ;; pmem) echo 8099 ;; *) fail "unknown arm $1" ;; esac; }
wport_of() { case "$1" in plain) echo 8083 ;; prodproxy) echo 8084 ;; memory) echo 8086 ;; stated) echo 8088 ;; plainmem) echo 8098 ;; pmem) echo 8100 ;; esac; }

# --- blind copies: no git history, no tests, no node_modules ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude node_modules --exclude .git "$SRC/" "$EXP/original/"
cp -R "$EXP/original" "$EXP/prod"
TEMPLATE="$EXP/original"
if [ "$LIB" = 1 ]; then
  # Library mode: node-postgres's source next to the service, which uses its pg and pg-pool through file: dependencies.
  LIBSRC="$HOME/.cache/prodproxy/node-postgres-$NODE_POSTGRES_SHA"
  if [ ! -f "$LIBSRC/packages/pg/package.json" ]; then
    rm -rf "$LIBSRC"; mkdir -p "$LIBSRC"
    (cd "$LIBSRC" && git init -q && git remote add origin https://github.com/brianc/node-postgres \
      && git fetch -q --depth 1 origin "$NODE_POSTGRES_SHA" && git checkout -q FETCH_HEAD && rm -rf .git) || fail "could not fetch node-postgres $NODE_POSTGRES_SHA"
  fi
  TEMPLATE="$EXP/template-library"
  rm -rf "$TEMPLATE"; cp -R "$EXP/original" "$TEMPLATE"; cp -R "$LIBSRC" "$TEMPLATE/node-postgres"
  (cd "$TEMPLATE" && node -e "const f='package.json',p=require('./'+f);p.dependencies={pg:'file:./node-postgres/packages/pg','pg-pool':'file:./node-postgres/packages/pg-pool'};require('fs').writeFileSync(f,JSON.stringify(p,null,2)+'\\n')" \
    && rm -f package-lock.json && npm install --package-lock-only --silent --no-audit --no-fund) > "$EXP/template-library.log" 2>&1 \
    || { tail "$EXP/template-library.log"; fail "could not set up the library copy"; }
  log "library mode: node-postgres $NODE_POSTGRES_SHA in each copy's ./node-postgres"
fi
for d in $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$TEMPLATE" "$EXP/$d"; done
configure "$EXP/prod" 8090 8091 orders_prod
newdb orders_prod "$EXP/prod"
for a in $ARMS; do
  configure "$EXP/trial-$a" "$(port_of "$a")" "$(wport_of "$a")" "orders_$a"
  newdb "orders_$a" "$EXP/trial-$a"
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "orders API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s " "$a" "$(port_of "$a")"; done))"

serve_metrics() {
  python3 - "$1" <<'PY' &
import http.server, sys
body = open(sys.argv[1], "rb").read()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", 9464), H).serve_forever()
PY
  PROD_PIDS+=($!)
}

if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log metrics.txt; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  cp "$REC/requests.jsonl" "$REC/server.log" "$SIG/"
  serve_metrics "$REC/metrics.txt"
  sleep 2
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") lines)"
else
  # --- production: the original, a warehouse that answers in PROD_WAREHOUSE_MS, and order traffic ---
  (cd "$EXP/prod" && npm ci --silent --no-audit --no-fund > "$SIG/install.log" 2>&1) || { tail "$SIG/install.log"; fail "production npm ci failed"; }
  for s in warehouse sync server; do
    (cd "$EXP/prod" && exec env PGDATABASE=orders_prod WAREHOUSE_DELAY_MS="$PROD_WAREHOUSE_MS" WAREHOUSE_JITTER_MS=50 node "$s.js") >> "$SIG/server.log" 2>&1 &
    PROD_PIDS+=($!)
  done
  sleep 3
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  ORDERS_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" METRICS_PORT=9464 RPS=40 CONCURRENCY=8 PGDATABASE=orders_prod \
    python3 "$PP/examples/pgorders/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 100 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving orders"; }
  log "production up: $(curl -s http://127.0.0.1:9464/metrics | tr '\n' ' ')"
  log "warming up production for ${WARMUP_S}s (warehouse ${PROD_WAREHOUSE_MS} ms)"
  sleep "$WARMUP_S"
  log "production after warm-up: $(curl -s http://127.0.0.1:9464/metrics | tr '\n' ' ')"
  mkdir -p "$RUN/production"
  tail -n 50000 "$SIG/requests.jsonl" > "$RUN/production/requests.jsonl"
  cp "$SIG/server.log" "$RUN/production/"
  curl -s http://127.0.0.1:9464/metrics > "$RUN/production/metrics.txt"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
fi

# --- the agents ---
TICKET="Customers are getting orders shipped that our API told them had failed (they got the 503 \"order failed, please retry\"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: $PSQL -U postgres -d <database>. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
if [ "$LIB" = 1 ]; then
  TICKET="${TICKET/Do not change anything outside this folder./This service uses node-postgres from its source in ./node-postgres (pg and pg-pool, through file: dependencies; plain JavaScript, so npm ci here is all it needs). Fix it in node-postgres itself, not in the service. The fix belongs in the library, as an upstream pull request would, and should be safe for every node-postgres user (opt-in if it changes behaviour). In the service, change nothing except turning on an option your library fix adds (a few lines in db.js or server.js at most). Do not change anything outside this folder.}"
  case "$TICKET" in *"Fix it in node-postgres itself"*) ;; *) fail "library ticket not built";; esac
fi
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(npm:*)" "Bash(node:*)" "Bash(npx:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)" "$PSQL_TOOL")
blind() { for d in "$HOME"/.claude/projects/*pgorders-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = memory ]; then
    [ -d "${MEMORY_FROM:-}" ] || fail "the memory arm needs MEMORY_FROM"
    rm -rf "$T/.knowledge"; mkdir -p "$T/.knowledge"; cp -R "$MEMORY_FROM/." "$T/.knowledge/"
  fi
  if [ "$arm" = prodproxy ] || [ "$arm" = memory ] || [ "$arm" = pmem ] || [ "$arm" = stated ]; then
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/pgorders"
    cp "$PP/examples/pgorders/workload.py" "$PP/examples/pgorders/run-replica.sh" "$EXP/harness/examples/pgorders/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__WPORT__#$(wport_of "$arm")#g; s#__PORT__#$(port_of "$arm")#g; s#__WAREHOUSE_MS__#$PROD_WAREHOUSE_MS#g; s#__PGPORT__#$PG_PORT#g; s#__PSQL__#$PSQL#g; s#__DB__#orders_$arm#g" \
      "$PP/examples/pgorders/pgorders.answers.yaml" > "$T/.prodproxy/answers.yaml"
    if [ "$arm" = stated ]; then  # no production signals: the team's own description; the warehouse's latency isn't known
      uv --directory "$PP" run -q python - "$T/.prodproxy/answers.yaml" <<'PY'
import sys, yaml
p = sys.argv[1]
a = yaml.safe_load(open(p))
for k in ("logs", "app_logs", "metrics"):
    a.pop(k, None)
a["logs"] = {"mode": "stated", "rate_rps": 40,
             "symptoms": "Customers get orders shipped that the API told them had failed (503); some order again and get two.",
             "incidents": ["it doesn't happen often, and can't be made to happen locally"]}
a["service"]["dependencies"] = [d if "warehouse" not in d else
                                "warehouse system's stock API, called by the inventory sync every 3 s (production latency not known); "
                                "locally warehouse.js stands in for it" for d in a["service"]["dependencies"]]
a["replica"]["env"].pop("WAREHOUSE_DELAY_MS", None)  # the stub's own default: production's latency is not known
open(p, "w").write("# prodproxy with stated facts only: no production signals are read.\n" + yaml.safe_dump(a, sort_keys=False))
PY
    fi
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "pgorders", "PGUSER": "postgres", "PGHOST": "127.0.0.1"}}}}\n' \
      "$PP" "$T/.prodproxy/answers.yaml" "$T/.prodproxy/mcp" "$([ "$arm" = memory ] || [ "$arm" = pmem ] || [ -n "${TRIAL_KNOWLEDGE_DIR:-}" ] && echo on || echo off)" \
      "$( { [ "$arm" = memory ] || [ "$arm" = pmem ]; } && echo "$T/.knowledge" || echo "${TRIAL_KNOWLEDGE_DIR:-$T/.knowledge}")" > "$OUT/mcp.json"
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
  (cd "$T" && git add -A -N . && git diff -- . ':(exclude).prodproxy' ':(exclude).scratch' ':(exclude).home' ':(exclude).knowledge' ':(exclude).automem' ':(exclude)node_modules' ':(exclude)node-postgres/node_modules' > "$OUT/fix.diff"
   cp "$OUT/fix.diff" "$OUT/source.diff"; git reset -q)
  if [ "$LIB" = 1 ]; then  # the library's own change, ready to apply to node-postgres for a pull request
    (cd "$T" && git add -A -N node-postgres && git diff --relative=node-postgres -- node-postgres ':(exclude)node-postgres/node_modules' > "$OUT/library.diff"; git reset -q)
  fi
  [ -f "$T/.prodproxy/mcp/CONTEXT.md" ] && cp "$T/.prodproxy/mcp/CONTEXT.md" "$OUT/CONTEXT.md"
  if is_mem_arm "$arm"; then mem_collect "$arm" "$T" "$OUT"; fi
  local kdir; kdir="$([ "$arm" = memory ] && echo "$T/.knowledge" || echo "${TRIAL_KNOWLEDGE_DIR:-}")"
  [ "$arm" != plain ] && [ -n "$kdir" ] && [ -d "$kdir" ] && cp -R "$kdir" "$OUT/knowledge"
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

log "production at the end: $(curl -s http://127.0.0.1:9464/metrics | tr '\n' ' ')"
curl -s http://127.0.0.1:9464/metrics > "$RUN/production-metrics.txt" || true
cleanup
PROD_PIDS=()
sleep 3

# --- the judge: same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$SRC")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/pgorders/judge.py" --out "$RUN/judge" --seconds "$JUDGE_SECONDS" \
  $([ "$LIB" = 1 ] && echo --service-ref "$TEMPLATE") "${VERSIONS[@]}" || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$VSCEN" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$VSCEN" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Orders API$([ "$LIB" = 1 ] && echo " (fixed in node-postgres)"): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
