#!/usr/bin/env bash
# The sign-ups API (BullMQ #5220), with and without prodproxy: plain Claude Code and Claude Code with prodproxy each get
# a blind copy of the service and the same short ticket, at the same time. Meanwhile the original runs as "production":
# against a managed-Redis stand-in (managed.py) whose maintenance fails the primary endpoint over three times, under an
# orchestrator (supervisor.py) that restarts the container when its liveness probe fails, and with a mail-provider
# stand-in (mail.py) that logs every delivery. In production the worker spins at 100% CPU after a failover, the
# service stops answering, the orchestrator kills it, and jobs it had in flight can run again. Locally Redis never
# drops a connection and nothing goes wrong. A judge the agents never see then scores the original and both arms'
# versions.
#
#   bash examples/bqworker/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/bqworker-experiments/latest/run.log
#
# Needs redis-server on PATH (macOS: brew install redis).
# Settings (environment): EXP (~/bqworker-exp), MODEL (claude-opus-5-5), WARMUP_S (360), MAINTENANCE_AFTER_S (150),
# AGENT_LIMIT_S (4500), ARMS ("plain prodproxy"), SIGNALS_FROM (a run folder whose recorded production to reuse).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$PP/examples/bqworker/service"
EXP="${EXP:-$HOME/bqworker-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S="${WARMUP_S:-360}"
MAINTENANCE_AFTER_S="${MAINTENANCE_AFTER_S:-150}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
SCENARIO=bqworker-5220
EXPS="$PP/.prodproxy/bqworker-experiments"
PORTS="8081 8082 8088 8089 8090 8097 6510 6511 6512 6513 6520 6521 6522 6530 6531 6532 6570 6571 6572 6574 6580 6581 6582 7510 7511 7512 7513 7520 7530 7570 7580"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/(lsmdb|pgorders|pgidle|pgpooler|rdfailover|chscale|pgfailover|bqworker)/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an experiment is already running: pkill -f examples/bqworker/ to stop it"; exit 1
  fi
  RUN="$EXPS/$(date +%Y%m%d-%H%M)-maintenance"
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

RUN="${RUN:-$EXPS/$(date +%Y%m%d-%H%M)-maintenance}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="${EXP:?}/signals"
PROD_PIDS=()
DEV_PIDS=()
cleanup() {
  for p in "${PROD_PIDS[@]:-}" "${DEV_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in $PORTS; do  # a hung Node.js process ignores SIGTERM, so these get SIGKILL
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill -9 "$p" 2>/dev/null || true; done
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
dev_of() { case "$1" in plain) echo 6510 ;; prodproxy) echo 6511 ;; plainmem) echo 6512 ;; pmem) echo 6513 ;; esac; }
devmail_of() { case "$1" in plain) echo 7510 ;; prodproxy) echo 7511 ;; plainmem) echo 7512 ;; pmem) echo 7513 ;; esac; }
ep_of() { case "$1" in prodproxy) echo 6520 ;; pmem) echo 6530 ;; esac; }
mail_of() { case "$1" in prodproxy) echo 7520 ;; pmem) echo 7530 ;; esac; }
configure() {  # $1 = copy, $2 = API port, $3 = its development Redis, $4 = its development mail stand-in
  sed -i.bak -e "s/process.env.PORT || 8075/process.env.PORT || $2/" -e "s/REDIS_PORT || 6379/REDIS_PORT || $3/" \
    -e "s#http://127.0.0.1:7575#http://127.0.0.1:$4#" "$1/server.js"
  rm -f "$1"/server.js.bak
  grep -q "REDIS_PORT || $3" "$1/server.js" || fail "could not set $1's default Redis port"
}

# --- blind copies: no git history, no node_modules ---
rm -rf "${EXP:?}/original" "${EXP:?}/prod" "${EXP:?}"/trial-* "${EXP:?}/devdeps" "$SIG"
mkdir -p "$EXP" "$SIG"
rsync -a --exclude node_modules --exclude .git "$SRC/" "$EXP/original/"
cp -R "$EXP/original" "$EXP/prod"
for a in $ARMS; do
  cp -R "$EXP/original" "$EXP/trial-$a"
  configure "$EXP/trial-$a" "$(port_of "$a")" "$(dev_of "$a")" "$(devmail_of "$a")"
  mkdir -p "$EXP/devdeps/$a"
  redis-server --port "$(dev_of "$a")" --bind 127.0.0.1 --save '' --appendonly no --dir "$EXP/devdeps/$a" > "$EXP/devdeps/$a/redis.log" 2>&1 &
  DEV_PIDS+=($!)
  python3 "$PP/examples/bqworker/mail.py" --port "$(devmail_of "$a")" --log "$EXP/devdeps/$a/mail.jsonl" > /dev/null 2>&1 &
  DEV_PIDS+=($!)
  (cd "$EXP/trial-$a" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "sign-ups API")
done
log "copies ready in $EXP (prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s (Redis :%s, mail :%s) " "$a" "$(port_of "$a")" "$(dev_of "$a")" "$(devmail_of "$a")"; done))"

FILES="requests.jsonl server.log redis-events.jsonl orchestrator-events.jsonl mail.jsonl"
if [ -n "${SIGNALS_FROM:-}" ]; then
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in $FILES; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; cp "$REC/$f" "$SIG/"; done
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") requests, $(wc -l < "$SIG/orchestrator-events.jsonl") orchestrator events)"
else
  # --- production: the original under the orchestrator, against the managed Redis, which runs maintenance ---
  (cd "$EXP/prod" && npm ci --silent --no-audit --no-fund > "$SIG/install.log" 2>&1) || { tail "$SIG/install.log"; fail "production npm ci failed"; }
  python3 "$PP/examples/bqworker/managed.py" --port 6580 --node 6581 --control 6582 --dir "$EXP/prod-redis" \
    --events "$SIG/redis-events.jsonl" --maintenance-after "$MAINTENANCE_AFTER_S" --resets 3 --every 20 --switch-s 2 \
    > "$SIG/managed.out" 2>&1 &
  PROD_PIDS+=($!)
  python3 "$PP/examples/bqworker/mail.py" --port 7580 --log "$SIG/mail.jsonl" > /dev/null 2>&1 &
  PROD_PIDS+=($!)
  for _ in $(seq 40); do lsof -nP -t -iTCP:6582 -sTCP:LISTEN >/dev/null 2>&1 && break; sleep 0.5; done
  lsof -nP -t -iTCP:6582 -sTCP:LISTEN >/dev/null 2>&1 || { tail "$SIG/managed.out"; fail "the managed Redis stand-in did not start"; }
  (cd "$EXP/prod" && exec env PORT=8090 REDIS_PORT=6580 MAIL_URL=http://127.0.0.1:7580 \
    python3 "$PP/examples/bqworker/supervisor.py" --port 8090 --events "$SIG/orchestrator-events.jsonl" --log "$SIG/server.log" \
    -- node server.js) > "$SIG/supervisor.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 5
  curl -sf --max-time 5 http://127.0.0.1:8090/health >/dev/null || { tail "$SIG/server.log"; fail "production API not answering"; }
  SIGNUP_ADDR=127.0.0.1:8090 REQUEST_LOG="$SIG/requests.jsonl" RPS=8 CONCURRENCY=16 \
    python3 "$PP/examples/bqworker/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 40 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up; warming up for ${WARMUP_S}s (maintenance at ${MAINTENANCE_AFTER_S}s: 3 failovers, 20 s apart)"
  sleep "$WARMUP_S"
  grep -q "Maintenance finished" "$SIG/redis-events.jsonl" || fail "the maintenance did not run (see $SIG/managed.out)"
  log "production after warm-up: $(wc -l < "$SIG/requests.jsonl") requests, $(grep -vc '"status": 202' "$SIG/requests.jsonl" || true) failed, $(grep -c 'started it again' "$SIG/orchestrator-events.jsonl" || true) restarts by the orchestrator"
  mkdir -p "$RUN/production"
  for f in $FILES; do cp "$SIG/$f" "$RUN/production/"; done
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
  # The recording is taken: stop production, so nothing the agents run can reach it.
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in 8090 6580 6581 6582 7580; do for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill -9 "$p" 2>/dev/null || true; done; done
  PROD_PIDS=()
  log "production stopped; the agents work from its recording"
fi
grep -q "started it again" "$SIG/orchestrator-events.jsonl" || fail "production never hung (no restarts by the orchestrator); the case is not reproduced"
grep -q "Stream isn't writeable" "$SIG/server.log" || fail "production's log shows no offline-queue errors; the case is not reproduced"

# --- the agents ---
TICKET="Last night some sign-ups timed out for a few minutes until the orchestrator restarted the service, and some users say they got their welcome email twice. Locally everything works. Find out what's going on and fix it, without making sign-ups slower.
The code is in this folder (Node.js; npm ci installs it; see README.md). A Redis and a stand-in for the mail provider are running for you; your copy's defaults point at them. redis-server and redis-cli are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(npm:*)" "Bash(node:*)" "Bash(npx:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(git diff:*)" "Bash(git status:*)"
  "Bash(redis-cli:*)" "Bash(redis-server:*)")
blind() { for d in "$HOME"/.claude/projects/*bqworker-exp*; do [ -d "$d" ] && rm -rf "${d:?}"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = prodproxy ] || [ "$arm" = pmem ]; then
    local ep; ep=$(ep_of "$arm")
    mkdir -p "$T/.prodproxy" "$EXP/harness/examples/bqworker"
    cp "$PP/examples/bqworker/workload.py" "$PP/examples/bqworker/managed.py" "$PP/examples/bqworker/mail.py" "$EXP/harness/examples/bqworker/"
    sed -e "s#__SIGNALS__#$SIG#g; s#__TRIAL__#$T#g; s#__PP__/#$EXP/harness/#g; s#__PORT__#$(port_of "$arm")#g; s#__EP1__#$((ep + 1))#g; s#__EP2__#$((ep + 2))#g; s#__EP__#$ep#g; s#__MAIL__#$(mail_of "$arm")#g" \
      "$PP/examples/bqworker/bqworker.answers.yaml" > "$T/.prodproxy/answers.yaml"
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "bqworker"}}}}\n' \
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

cleanup
PROD_PIDS=(); DEV_PIDS=()
sleep 3

# --- the judge: same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$SRC")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/bqworker/judge.py" --out "$RUN/judge" "${VERSIONS[@]}" || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" --line)" \
  || log "no verdict (see run.log)"
EXP_NAME="$(basename "$EXP")" python3 "$PP/suite/summarize.py" "$RUN" "Sign-ups API (BullMQ #5220): plain Claude Code vs Claude Code with prodproxy" $ARMS > /dev/null
log "done. Results: $RUN/RESULTS.md"
