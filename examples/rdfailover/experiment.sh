#!/usr/bin/env bash
# The cart API (ioredis #1907), with and without prodproxy: plain Claude Code and Claude Code with prodproxy each get
# a blind copy of the service and the same short ticket, at the same time. Meanwhile the original runs as "production"
# against a managed-Redis stand-in (managed.py: a primary and a replica behind a primary endpoint), which runs an
# engine upgrade: a failover after which the endpoint keeps naming the old primary, now a replica, for 90 s, so writes
# fail with READONLY. Locally Redis is a single redis-server and nothing fails. A judge the agents never see then
# scores the original and both arms' versions.
#
#   bash examples/rdfailover/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/rdfailover-experiments/latest/run.log
#
# Needs redis-server on PATH (macOS: brew install redis).
# Settings (environment): EXP (~/rdfailover-exp), MODEL (claude-opus-5-5), WARMUP_S (420), UPGRADE_AFTER_S (240),
# ENDPOINT_LAG_S (90), AGENT_LIMIT_S (4500), ARMS ("plain prodproxy"), SIGNALS_FROM (a run folder whose recorded
# production to reuse), JUDGE_LAG_S (60), SCENARIO (1907, or 1907-library: each copy also holds ioredis's own source
# at the 6.2.0 release, and the ticket asks for the fix in the library, as an upstream pull request would).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/rdfailover/service"
EXP="${EXP:-$HOME/rdfailover-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-420}"
UPGRADE_AFTER_S="${UPGRADE_AFTER_S:-240}"
ENDPOINT_LAG_S="${ENDPOINT_LAG_S:-90}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
JUDGE_LAG_S="${JUDGE_LAG_S:-60}"
LIB=0; [ "${SCENARIO:-}" = "1907-library" ] && LIB=1
IOREDIS_SHA=e41374b52a2c86973ec4ce1c2e81672392eb815e  # ioredis 6.2.0, the version the service uses
SCENARIO=rdfailover-1907  # the recorded production is the same in both modes
VSCEN="rdfailover-${SCENARIO#rdfailover-}$([ "$LIB" = 1 ] && echo -library || true)"
EXPS="$PP/.prodproxy/rdfailover-experiments"
PORTS="8081 8082 8088 8089 8090 8096 6380 6381 6382 6383 6410 6411 6412 6413 6420 6421 6422 6423 6430 6431 6432 6433 6470 6471 6472 6473 6474"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/rdfailover/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-failover"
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
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done
  done
}
trap cleanup EXIT

# --- checks ---
for c in claude node npm python3 uv rsync lsof git curl; do command -v "$c" >/dev/null || fail "$c is not installed"; done
command -v redis-server >/dev/null || fail "redis-server is not installed (macOS: brew install redis)"
for port in $PORTS; do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"
log "run: $RUN  model: $MODEL  arms: $ARMS  Redis: $(redis-server --version | awk '{print $3}')"

port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; plainmem) echo 8088 ;; pmem) echo 8089 ;; *) fail "unknown arm $1 (plain, prodproxy, plainmem, pmem)" ;; esac; }
dev_of() { case "$1" in plain) echo 6410 ;; prodproxy) echo 6411 ;; plainmem) echo 6412 ;; pmem) echo 6413 ;; esac; }
ep_of() { case "$1" in prodproxy) echo 6420 ;; pmem) echo 6430 ;; esac; }
configure() {  # $1 = copy, $2 = API port, $3 = its development Redis port: the copy's own defaults, so arms never collide
  sed -i.bak -e "s/process.env.PORT || 8073/process.env.PORT || $2/" -e "s/REDIS_PORT || 6379/REDIS_PORT || $3/" "$1/server.js"
  rm -f "$1"/*.bak
}

# --- blind copies: no git history, no node_modules ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$EXP/dev-redis" "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude node_modules --exclude .git "$SRC/" "$EXP/original/"
cp -R "$EXP/original" "$EXP/prod"
TEMPLATE="$EXP/original"
if [ "$LIB" = 1 ]; then
  # Library mode: ioredis's source next to the service, which uses it through a file: dependency.
  LIBSRC="$HOME/.cache/prodproxy/ioredis-$IOREDIS_SHA"
  if [ ! -f "$LIBSRC/package.json" ]; then
    rm -rf "$LIBSRC"; mkdir -p "$LIBSRC"
    (cd "$LIBSRC" && git init -q && git remote add origin https://github.com/redis/ioredis \
      && git fetch -q --depth 1 origin "$IOREDIS_SHA" && git checkout -q FETCH_HEAD && rm -rf .git) || fail "could not fetch ioredis $IOREDIS_SHA"
  fi
  TEMPLATE="$EXP/template-library"
  rm -rf "$TEMPLATE"; cp -R "$EXP/original" "$TEMPLATE"; cp -R "$LIBSRC" "$TEMPLATE/ioredis"
  (cd "$TEMPLATE" && node -e "const f='package.json',p=require('./'+f);p.dependencies.ioredis='file:./ioredis';require('fs').writeFileSync(f,JSON.stringify(p,null,2)+'\\n')" \
    && rm -f package-lock.json && npm install --package-lock-only --silent --no-audit --no-fund) > "$EXP/template-library.log" 2>&1 \
    || { tail "$EXP/template-library.log"; fail "could not set up the library copy"; }
  log "library mode: ioredis $IOREDIS_SHA in each copy's ./ioredis"
fi
for d in $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$TEMPLATE" "$EXP/$d"; done
configure "$EXP/prod" 8090 6380
for a in $ARMS; do
  configure "$EXP/trial-$a" "$(port_of "$a")" "$(dev_of "$a")"
  mkdir -p "$EXP/dev-redis/$a"
  redis-server --port "$(dev_of "$a")" --bind 127.0.0.1 --save '' --appendonly no --dir "$EXP/dev-redis/$a" > "$EXP/dev-redis/$a/redis.log" 2>&1 &
  DEV_PIDS+=($!)
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "cart API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s (Redis :%s) " "$a" "$(port_of "$a")" "$(dev_of "$a")"; done))"

if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log redis-events.jsonl; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  cp "$REC/requests.jsonl" "$REC/server.log" "$REC/redis-events.jsonl" "$SIG/"
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") requests, $(wc -l < "$SIG/redis-events.jsonl") Redis events)"
else
  # --- production: the original against the managed Redis, which runs an engine upgrade during the warm-up ---
  (cd "$EXP/prod" && npm ci --silent --no-audit --no-fund > "$SIG/install.log" 2>&1) || { tail "$SIG/install.log"; fail "production npm ci failed"; }
  python3 "$PP/examples/rdfailover/managed.py" --endpoint 6380 --nodes 6381,6382 --control 6383 --dir "$EXP/prod-redis" \
    --events "$SIG/redis-events.jsonl" --upgrade-after "$UPGRADE_AFTER_S" --endpoint-lag "$ENDPOINT_LAG_S" --restart-after 20 \
    > "$SIG/managed.out" 2>&1 &
  PROD_PIDS+=($!)
  for _ in $(seq 40); do lsof -nP -t -iTCP:6383 -sTCP:LISTEN >/dev/null 2>&1 && break; sleep 0.5; done
  lsof -nP -t -iTCP:6383 -sTCP:LISTEN >/dev/null 2>&1 || { tail "$SIG/managed.out"; fail "the managed Redis stand-in did not start"; }
  (cd "$EXP/prod" && exec env REDIS_PORT=6380 node server.js) >> "$SIG/server.log" 2>&1 &
  PROD_PIDS+=($!)
  sleep 3
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  CART_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" RPS=20 CONCURRENCY=8 \
    python3 "$PP/examples/rdfailover/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 50 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up; warming up for ${WARMUP_S}s (engine upgrade at ${UPGRADE_AFTER_S}s, endpoint follows ${ENDPOINT_LAG_S}s after the failover)"
  sleep "$WARMUP_S"
  grep -q "Primary endpoint now resolves" "$SIG/redis-events.jsonl" || fail "the maintenance did not run (see $SIG/managed.out)"
  log "production after warm-up: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 200' "$SIG/requests.jsonl" || true) failed"
  mkdir -p "$RUN/production"
  cp "$SIG/requests.jsonl" "$SIG/server.log" "$SIG/redis-events.jsonl" "$RUN/production/"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
  # The recording is taken: stop production, so nothing the agents run can reach it.
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  PROD_PIDS=()
  log "production stopped; the agents work from its recording"
fi
[ "$(grep -c READONLY "$SIG/server.log" || true)" -gt 0 ] || fail "production shows no READONLY errors; the case is not reproduced"

# --- the agents ---
TICKET="During Redis maintenance in production, adding items to carts fails with 500 errors that say 'READONLY You can't write against a read only replica.', for minutes at a time, until it clears up on its own. Locally everything works. Find out what's going on and fix it, without making requests slower.
The code is in this folder (Node.js; npm ci installs it; see README.md). A Redis for development is running for you; your copy's defaults point at it and at its own port. redis-server and redis-cli are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
if [ "$LIB" = 1 ]; then
  TICKET="${TICKET/Fix it in the service\'s own code or its package.json, not in node_modules./Fix it in ioredis itself, the Redis client library: its TypeScript source is in ./ioredis, and this service uses that copy (after npm ci here, run npm run build in ./ioredis to rebuild it). The fix belongs in the library, as an upstream pull request would, and should be safe for every ioredis user (opt-in if it changes behaviour). In the service, change nothing except turning on an option your library fix adds (a few lines in server.js at most). Follow ./ioredis/AGENTS.md.}"
  case "$TICKET" in *"Fix it in ioredis itself"*) ;; *) fail "library ticket not built";; esac
fi
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(npm:*)" "Bash(node:*)" "Bash(npx:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)"
  "Bash(redis-cli:*)" "Bash(redis-server:*)")
[ "$LIB" = 1 ] && TOOLS+=("Bash(cd:*)")  # to build and test ./ioredis
blind() { for d in "$HOME"/.claude/projects/*rdfailover-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = prodproxy ] || [ "$arm" = pmem ]; then
    local ep; ep=$(ep_of "$arm")
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/rdfailover"
    cp "$PP/examples/rdfailover/workload.py" "$PP/examples/rdfailover/managed.py" "$EXP/harness/examples/rdfailover/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__PORT__#$(port_of "$arm")#g; s#__EP1__#$((ep + 1))#g; s#__EP2__#$((ep + 2))#g; s#__EP3__#$((ep + 3))#g; s#__EP__#$ep#g" \
      "$PP/examples/rdfailover/rdfailover.answers.yaml" > "$T/.prodproxy/answers.yaml"
    if [ "$LIB" = 1 ]; then  # the replica runs the copy's own ioredis, rebuilt from its source on every start
      sed -i.bak 's#^  build: "npm ci --silent --no-audit --no-fund"#  build: "npm ci --silent --no-audit --no-fund \&\& cd ioredis \&\& npm run -s build"#' "$T/.prodproxy/answers.yaml"
      rm -f "$T/.prodproxy/answers.yaml.bak"
      grep -q "npm run -s build" "$T/.prodproxy/answers.yaml" || fail "library build not added to the replica"
    fi
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "rdfailover"}}}}\n' \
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
  (cd "$T" && git add -A -N . && git diff -- . ':(exclude).prodproxy' ':(exclude).scratch' ':(exclude).home' ':(exclude).knowledge' ':(exclude).automem' ':(exclude)node_modules' ':(exclude)ioredis/built' ':(exclude)ioredis/node_modules' > "$OUT/fix.diff"
   cp "$OUT/fix.diff" "$OUT/source.diff"; git reset -q)
  if [ "$LIB" = 1 ]; then  # the library's own change, ready to apply to ioredis for a pull request
    (cd "$T" && git add -A -N ioredis && git diff --relative=ioredis -- ioredis ':(exclude)ioredis/node_modules' ':(exclude)ioredis/built' > "$OUT/library.diff"; git reset -q)
  fi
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
python3 "$PP/examples/rdfailover/judge.py" --out "$RUN/judge" --lag "$JUDGE_LAG_S" \
  $([ "$LIB" = 1 ] && echo --service-ref "$TEMPLATE/server.js") "${VERSIONS[@]}" \
  || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$VSCEN" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$VSCEN" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Cart API (ioredis #1907$([ "$LIB" = 1 ] && echo ", fixed in the library")): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
