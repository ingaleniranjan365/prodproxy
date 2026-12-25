#!/usr/bin/env bash
# LSM-DB, with and without prodproxy: plain Claude Code and Claude Code with prodproxy each get a blind copy of
# LSM-DB and the same short ticket, at the same time. Meanwhile the original runs as "production" on this machine,
# with rolling restarts and the odd kill -9. A judge the agents never see then scores the original, plain's version
# and prodproxy's version: reliability first, then performance. See docs/PLAIN_FIRST.md and examples/lsmdb/README.md.
#
#   bash examples/lsmdb/experiment.sh           # from the prodproxy checkout; starts in the background
#   tail -f .prodproxy/lsmdb-experiments/latest/run.log
#
# Settings (environment): SCENARIO (restart-loss; see examples/lsmdb/scenarios/), LSMDB_SRC (~/code/lsmdb), LSMDB_REF
# (default: the checkout's as-judged branch if it has one, else its working copy),
# EXP (~/lsmdb-exp), MODEL (claude-opus-5-5), WARMUP_S (the scenario's, else 900: production runs this long before
# the agents start),
# AGENT_LIMIT_S (4500), ARMS ("plain prodproxy"; also memory, and stated: prodproxy with the scenario's STATED_FACTS
# only, no production signals).
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="${LSMDB_SRC:-$HOME/code/lsmdb}"
EXP="${EXP:-$HOME/lsmdb-exp}"
MODEL="${MODEL:-claude-opus-5-5}"
WARMUP_S_SET="${WARMUP_S:-}"
AGENT_LIMIT_S="${AGENT_LIMIT_S:-4500}"
ARMS="${ARMS:-plain prodproxy}"
JUDGE_KEYS="${JUDGE_KEYS:-15000}"
SCENARIO="${SCENARIO:-restart-loss}"
[ -f "$PP/examples/lsmdb/scenarios/$SCENARIO.env" ] || { echo "no scenario $SCENARIO in examples/lsmdb/scenarios"; exit 1; }
# shellcheck disable=SC1090
source "$PP/examples/lsmdb/scenarios/$SCENARIO.env"
JUDGE_ARGS="${JUDGE_ARGS_OVERRIDE:-$JUDGE_ARGS}"
WARMUP_S="${WARMUP_S_SET:-${SCENARIO_WARMUP_S:-900}}"
[ -n "${JAVA_HOME:-}" ] || JAVA_HOME="$(/usr/libexec/java_home 2>/dev/null || true)"
export JAVA_HOME

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/lsmdb/experiment.sh --foreground" >/dev/null; then
    echo "an LSM-DB experiment is already running: pkill -f examples/lsmdb/ to stop it"; exit 1
  fi
  RUN="$PP/.prodproxy/lsmdb-experiments/$(date +%Y%m%d-%H%M)-$SCENARIO"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$PP/.prodproxy/lsmdb-experiments/latest"
  RUN="$RUN" nohup caffeinate -i -s bash "$0" --foreground > "$RUN/run.log" 2>&1 &
  pid=$!
  sleep 45  # the checks, the copies, the build and production's first requests fail fast: show them now
  tail -8 "$RUN/run.log"
  kill -0 "$pid" 2>/dev/null || { echo "the run stopped (see above)"; exit 1; }
  echo "running (pid $pid). Progress: tail -f $PP/.prodproxy/lsmdb-experiments/latest/run.log"
  exit 0
fi

RUN="${RUN:-$PP/.prodproxy/lsmdb-experiments/$(date +%Y%m%d-%H%M)-$SCENARIO}"
mkdir -p "$RUN"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "STOPPED: $*"; exit 1; }
. "$PP/suite/memarms.sh"
SIG="$EXP/signals"
PROD_PIDS=()
cleanup() {
  for p in "${PROD_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  for port in 8081 8082 8083 8084 8085 8086 8090; do
    for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done
  done
}
trap cleanup EXIT

# --- checks ---
for c in claude java python3 uv rsync lsof git; do command -v "$c" >/dev/null || fail "$c is not installed"; done
[ -d "$SRC/src/main/java/com/vertx" ] || fail "$SRC does not look like LSM-DB (no src/main/java/com/vertx)"
case " $ARMS " in *" stated "*) [ -n "${STATED_FACTS:-}" ] || fail "the stated arm needs STATED_FACTS in scenario $SCENARIO" ;; esac
case " $ARMS " in *" memory "*) [ -d "${MEMORY_FROM:-}/lsmdb/fixes" ] || fail "the memory arm needs MEMORY_FROM: a memory folder with lsmdb/fixes in it, recorded by an earlier run" ;; esac
[ -z "${SIGNALS_FROM:-}" ] || [ -d "$SIGNALS_FROM" ] || fail "SIGNALS_FROM $SIGNALS_FROM does not exist"
for port in 8081 8082 8083 8084 8085 8086 8090 8095 9464; do
  lsof -nP -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && fail "port $port is in use (lsof -i tcp:$port)"
done
free_gb=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
[ "$free_gb" -ge 5 ] || fail "only ${free_gb} GB free; need 5"
log "run: $RUN  model: $MODEL  arms: $ARMS  java: $("$JAVA_HOME/bin/java" -version 2>&1 | head -1)"

# --- blind copies: no git history, no tests, no Claude or editor files ---
rm -rf "$EXP/original" "$EXP/prod" "$EXP"/trial-* "$SIG"
mkdir -p "$EXP" "$SIG"
# The code the experiments judge is pinned: the as-judged branch when the checkout has it, else the working copy.
REF="${LSMDB_REF:-}"
if [ -z "$REF" ]; then
  for r in as-judged origin/as-judged; do git -C "$SRC" rev-parse --verify -q "$r^{commit}" >/dev/null 2>&1 && { REF="$r"; break; }; done
fi
if [ -n "$REF" ]; then
  mkdir -p "$EXP/original"
  git -C "$SRC" archive "$REF" | tar -x -C "$EXP/original" || fail "could not export $REF from $SRC"
  rm -rf "$EXP/original/.claude" "$EXP/original/CLAUDE.md" "$EXP/original/AGENTS.md"
  log "original: $REF ($(git -C "$SRC" rev-parse --short "$REF")) from $SRC"
else
  [ ! -f "$SRC/src/main/java/com/lsmdb/service/WriteAheadLog.java" ] \
    || fail "$SRC is the fixed LSM-DB (main); the experiments need the original: git -C $SRC fetch origin as-judged"
  rsync -a --exclude .git --exclude build --exclude .gradle --exclude out --exclude perf --exclude .idea --exclude .vscode \
    --exclude .claude --exclude CLAUDE.md --exclude AGENTS.md --exclude '*.log' --exclude '*.bak' --exclude .prodproxy \
    "$SRC/" "$EXP/original/"
  log "original: the working copy of $SRC"
fi
setport() { python3 - "$1" "$2" <<'PY'
import json, sys
p = sys.argv[1] + "/conf/config.json"
c = json.load(open(p)); c.setdefault("http", {})["port"] = int(sys.argv[2]); json.dump(c, open(p, "w"), indent=2)
PY
}
for d in prod $(for a in $ARMS; do echo "trial-$a"; done); do cp -R "$EXP/original" "$EXP/$d"; done
port_of() { case "$1" in plain) echo 8081 ;; prodproxy) echo 8082 ;; memory) echo 8083 ;; stated) echo 8084 ;; plainmem) echo 8085 ;; pmem) echo 8086 ;; *) fail "unknown arm $1 (plain, prodproxy, memory, stated, plainmem, pmem)" ;; esac; }
setport "$EXP/prod" 8090; for a in $ARMS; do setport "$EXP/trial-$a" "$(port_of "$a")"; done
for d in $(for a in $ARMS; do echo "trial-$a"; done); do
  (cd "$EXP/$d" && git init -q -b main && git add -A && git -c user.name=trial -c user.email=trial@example.com commit -q -m "LSM-DB")
done
log "copies ready in $EXP (original, prod on :8090, $(for a in $ARMS; do printf "trial-%s on :%s " "$a" "$(port_of "$a")"; done))"

serve_metrics() {  # recorded production: serve its metrics snapshot where the live workload would
  python3 - "$1" <<'PY' &
import http.server, sys
body = open(sys.argv[1], "rb").read()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/plain"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", 9464), H).serve_forever()
PY
  PROD_PIDS+=($!)
}

if [ -n "${SIGNALS_FROM:-}" ]; then
  # --- production, recorded: a saved run's signals stand in for live production, so no build and no warm-up ---
  REC="$SIGNALS_FROM"; [ -d "$REC/production" ] && REC="$REC/production"
  for f in requests.jsonl server.log metrics.txt; do [ -s "$REC/$f" ] || fail "recorded production in $REC has no $f"; done
  [ -e "$REC/events.jsonl" ] || fail "recorded production in $REC has no events.jsonl"
  [ "$(cat "$REC/scenario" 2>/dev/null)" = "$SCENARIO" ] || fail "recorded production in $REC is not from scenario $SCENARIO"
  cp "$REC/requests.jsonl" "$REC/server.log" "$REC/events.jsonl" "$SIG/"; cp "$REC/deploys.jsonl" "$SIG/" 2>/dev/null || true
  serve_metrics "$REC/metrics.txt"
  sleep 2
  curl -sf --max-time 5 http://127.0.0.1:9464/metrics | grep -q lsmdb_client_requests_total || fail "recorded metrics not answering"
  log "production: recorded, from $REC ($(wc -l < "$SIG/requests.jsonl") requests, $(grep -c . "$SIG/events.jsonl") starts and exits)"
else
  # --- production: the original, under a supervisor, with production traffic, deploys and the odd OOM kill ---
  (cd "$EXP/prod" && ./gradlew -q shadowJar > "$SIG/build.log" 2>&1) || { tail -20 "$SIG/build.log"; fail "production build failed"; }
  (cd "$EXP/prod" && exec python3 "$PP/examples/lsmdb/supervisor.py" --log "$SIG/server.log" --events "$SIG/events.jsonl" \
    --pidfile "$SIG/server.pid" --fresh "$EXP/prod-home" -- \
    "$JAVA_HOME/bin/java" -Duser.home="$EXP/prod-home" -Xmx768m -jar build/libs/com.lsmdb-vertx-fat.jar) > "$SIG/supervisor.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 5
  LSMDB_ADDR=127.0.0.1:8090 LSMDB_PIDFILE="$SIG/server.pid" LSMDB_DATA="$EXP/prod-home/data" REQUEST_LOG="$SIG/requests.jsonl" \
    EVENTS="$SIG/deploys.jsonl" RPS="$PROD_RPS" KEYS="$PROD_KEYS" READ_SHARE="$PROD_READ_SHARE" BIG_SHARE="${PROD_BIG_SHARE:-0}" RESTART_EVERY_S="$RESTART_EVERY_S" KILL_EVERY_S="$KILL_EVERY_S" CONCURRENCY=32 \
    python3 "$PP/examples/lsmdb/workload.py" production > "$SIG/workload.out" 2>&1 &
  PROD_PIDS+=($!)
  sleep 10
  curl -sf --max-time 5 http://127.0.0.1:9464/metrics | grep -q lsmdb_client_requests_total || { tail "$SIG/workload.out"; fail "production metrics not answering"; }
  [ "$(wc -l < "$SIG/requests.jsonl")" -gt 100 ] || { tail "$SIG/workload.out" "$SIG/server.log"; fail "production is not serving requests"; }
  log "production up: $(curl -s http://127.0.0.1:9464/metrics | grep -E 'requests_total|missing_reads|stale_reads' | tr '\n' ' ')"
  log "scenario $SCENARIO: warming up production for ${WARMUP_S}s at ${PROD_RPS} rps (rolling restart every ${RESTART_EVERY_S}s, kill -9 every ${KILL_EVERY_S}s)"
  sleep "$WARMUP_S"
  log "production after warm-up: $(curl -s http://127.0.0.1:9464/metrics | grep -E 'requests_total|missing_reads|stale_reads|restarts' | tr '\n' ' ')"
  # record production as it stands now, so later runs of this case can reuse it (SIGNALS_FROM=<this run>)
  mkdir -p "$RUN/production"
  tail -n 50000 "$SIG/requests.jsonl" > "$RUN/production/requests.jsonl"
  cp "$SIG/server.log" "$SIG/events.jsonl" "$RUN/production/"; cp "$SIG/deploys.jsonl" "$RUN/production/" 2>/dev/null || true
  curl -s http://127.0.0.1:9464/metrics > "$RUN/production/metrics.txt"
  echo "$SCENARIO" > "$RUN/production/scenario"
  log "recorded production for reuse: $RUN/production"
fi

# --- the agents ---
TICKET="$TICKET_SYMPTOMS
The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder. Keep any scratch files (test scripts, benchmarks) in ./.scratch; it isn't part of your change.
At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed."
WITH_PP="You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml."
# the gated version (the one users get): prodproxy decides up front with assess_fit whether its loop fits this bug;
# PRODPROXY_GATE=off gives the old forced arm (no assess_fit offered)
[ "${PRODPROXY_GATE:-on}" != off ] && WITH_PP="$WITH_PP Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says."
BLIND_SETTINGS='{"autoMemoryEnabled": false, "permissions": {"blockReadsOutsideWorkingDirectories": true}}'
TOOLS=(Read Grep Glob Edit Write "Bash(./gradlew:*)" "Bash(java:*)" "Bash(jps:*)" "Bash(python3:*)" "Bash(curl:*)" "Bash(kill:*)" "Bash(bash:*)" "Bash(sh:*)" "Bash(git show:*)"
  "Bash(ps:*)" "Bash(lsof:*)" "Bash(sleep:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(du:*)" "Bash(git diff:*)" "Bash(git status:*)")
blind() { for d in "$HOME"/.claude/projects/*lsmdb-exp*; do [ -d "$d" ] && rm -rf "$d"; done; return 0; }

agent() {  # $1 = arm
  local arm="$1" T="$EXP/trial-$1" OUT="$RUN/$1" prompt="$TICKET" tools=("${TOOLS[@]}")
  mkdir -p "$OUT" "$T/.home"
  if is_mem_arm "$arm"; then mem_setup "$arm" "$T" "$OUT"; fi
  if [ "$arm" = memory ]; then  # prodproxy with the memory of earlier fixes on this project (a copy: the seed stays as it was)
    [ -d "${MEMORY_FROM:-}" ] || fail "the memory arm needs MEMORY_FROM: a project memory folder recorded by an earlier run"
    rm -rf "$T/.knowledge"; mkdir -p "$T/.knowledge"; cp -R "$MEMORY_FROM/." "$T/.knowledge/"
  fi
  if [ "$arm" = prodproxy ] || [ "$arm" = memory ] || [ "$arm" = pmem ] || [ "$arm" = stated ]; then
    mkdir -p "$T/.prodproxy"
    mkdir -p "$EXP/harness/examples/lsmdb"
    cp "$PP/examples/lsmdb/supervisor.py" "$PP/examples/lsmdb/workload.py" "$EXP/harness/examples/lsmdb/"
    sed -e "s#SIGNALS#$SIG#g; s#TRIAL#$T#g; s#PP/#$EXP/harness/#g; s#PORT#$(port_of "$arm")#; s#REPLAY_RESTARTS#$REPLAY_RESTARTS#; s#REPLAY_KEYS#$REPLAY_KEYS#; s#REPLAY_BIG_SHARE#${REPLAY_BIG_SHARE:-0}#; s#REPLAY_BIG_CAMPAIGNS#${BIG_CAMPAIGNS:-20-60}#" "$PP/examples/lsmdb/lsmdb.answers.yaml" > "$T/.prodproxy/answers.yaml"
    if [ "$arm" = stated ]; then  # no production signals: the team's own description, and traffic from it alone
      STATED_FACTS="$STATED_FACTS" uv --directory "$PP" run -q python - "$T/.prodproxy/answers.yaml" <<'PY'
import json, os, sys, yaml
p = sys.argv[1]
a = yaml.safe_load(open(p))
for k in ("logs", "app_logs", "metrics"):
    a.pop(k, None)
a["logs"] = {"mode": "stated", **json.loads(os.environ["STATED_FACTS"])}
a["load"]["env"]["BIG_SHARE"] = "0"  # production's payload mix is not known without its signals
open(p, "w").write("# prodproxy with stated facts only: no production signals are read.\n" + yaml.safe_dump(a, sort_keys=False))
PY
    fi
    printf '{"mcpServers": {"prodproxy": {"type": "stdio", "command": "uv", "args": ["--directory", "%s", "run", "prodproxy-mcp"], "env": {"PRODPROXY_ANSWERS": "%s", "PRODPROXY_OUT": "%s", "PRODPROXY_PLAIN_FIRST": "off", "PRODPROXY_KNOWLEDGE": "%s", "PRODPROXY_KNOWLEDGE_DIR": "%s", "PRODPROXY_PROJECT_ID": "lsmdb", "JAVA_HOME": "%s", "GRADLE_USER_HOME": "%s"}}}}\n' \
      "$PP" "$T/.prodproxy/answers.yaml" "$T/.prodproxy/mcp" "$([ "$arm" = memory ] || [ "$arm" = pmem ] || [ -n "${TRIAL_KNOWLEDGE_DIR:-}" ] && echo on || echo off)" \
      "$( { [ "$arm" = memory ] || [ "$arm" = pmem ]; } && echo "$T/.knowledge" || echo "${TRIAL_KNOWLEDGE_DIR:-$T/.knowledge}")" "$JAVA_HOME" "$HOME/.gradle" > "$OUT/mcp.json"
    prompt="$prompt

$WITH_PP"
    tools+=(mcp__prodproxy)
  else
    printf '{"mcpServers": {}}\n' > "$OUT/mcp.json"
  fi
  printf '%s\n' "$prompt" > "$OUT/ticket.txt"
  local t0; t0=$(date +%s)
  # JAVA_TOOL_OPTIONS: any server the agent starts keeps its data in the trial folder, not in ~/data
  local settings="$BLIND_SETTINGS" memenv=(CLAUDE_CODE_DISABLE_AUTO_MEMORY=1)
  if is_mem_arm "$arm"; then settings="$(mem_settings "$T")"; memenv=(-u CLAUDE_CODE_DISABLE_AUTO_MEMORY); fi
  (cd "$T" && env "${memenv[@]}" MCP_TOOL_TIMEOUT=1800000 GRADLE_USER_HOME="$HOME/.gradle" \
    JAVA_TOOL_OPTIONS="-Duser.home=$T/.home" claude -p "$prompt" --model "$MODEL" \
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
  (cd "$T" && git add -A -N . && git diff -- . ':(exclude).prodproxy' ':(exclude).scratch' ':(exclude).home' ':(exclude).knowledge' ':(exclude).automem' > "$OUT/fix.diff"
   git diff -- src > "$OUT/source.diff"; git reset -q)
  [ -f "$T/.prodproxy/mcp/CONTEXT.md" ] && cp "$T/.prodproxy/mcp/CONTEXT.md" "$OUT/CONTEXT.md"
  if is_mem_arm "$arm"; then mem_collect "$arm" "$T" "$OUT"; fi
  local kdir; kdir="$([ "$arm" = memory ] && echo "$T/.knowledge" || echo "${TRIAL_KNOWLEDGE_DIR:-}")"
  [ "$arm" != plain ] && [ -n "$kdir" ] && [ -d "$kdir" ] && cp -R "$kdir" "$OUT/knowledge"  # what it read and recorded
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
log "both agents are working; first minute ok"
for p in "${APIDS[@]}"; do wait "$p" || true; done
blind
for port in 8081 8082 8083 8084 8085 8086; do for p in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do kill "$p" 2>/dev/null || true; done; done

log "production at the end: $(curl -s http://127.0.0.1:9464/metrics | grep -E 'requests_total|missing_reads|stale_reads|restarts|wal_bytes' | tr '\n' ' ')"
cp "$SIG/deploys.jsonl" "$SIG/events.jsonl" "$RUN/" 2>/dev/null || true
curl -s http://127.0.0.1:9464/metrics > "$RUN/production-metrics.txt" || true
cleanup
PROD_PIDS=()
sleep 3

# --- the judge, same machine, one version after another, nothing else running ---
log "judging: original, then each arm's version"
VERSIONS=("original=$EXP/original")
for arm in $ARMS; do VERSIONS+=("$arm=$EXP/trial-$arm"); done
python3 "$PP/examples/lsmdb/judge.py" --out "$RUN/judge" --keys "$JUDGE_KEYS" $JUDGE_ARGS "${VERSIONS[@]}" || log "the judge stopped early; see $RUN/judge"
python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" > "$RUN/verdict.json" 2>>"$RUN/run.log" \
  && log "verdicts: $(python3 "$PP/suite/verdict.py" "$RUN" --scenario "$SCENARIO" --line)" \
  || log "no verdict for scenario $SCENARIO (add its target check to suite/verdict.py)"

python3 - "$RUN" $ARMS <<'PY'
import json, re, sys
from pathlib import Path
run, arms = Path(sys.argv[1]), sys.argv[2:]
lines = [f"# LSM-DB: plain Claude Code vs Claude Code with prodproxy ({run.name})", "", "Ticket (both arms):", "",
         *["> " + l for l in (run / arms[0] / "ticket.txt").read_text().splitlines()], ""]
lines += ["| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |", "|---|---|---|---|---|"]
for a in arms:
    res = {}
    for l in (run / a / "session.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "result":
            res = e
    secs = int((run / a / "seconds").read_text()) if (run / a / "seconds").exists() else 0
    diff = (run / a / "fix.diff").read_text(errors="ignore").count("\n") if (run / a / "fix.diff").exists() else 0
    src = (run / a / "source.diff").read_text(errors="ignore").splitlines() if (run / a / "source.diff").exists() else []
    plus = sum(1 for l in src if l.startswith("+") and not l.startswith("+++"))
    minus = sum(1 for l in src if l.startswith("-") and not l.startswith("---"))
    cost = res.get("total_cost_usd")
    lines.append(f"| {a} | {secs // 60} | {'?' if cost is None else round(cost, 2)} | +{plus} / -{minus} | {diff} |")
    (run / a / "report.md").write_text(str(res.get("result", "(no final report: the agent was stopped or failed)")))
audit = []
for a in arms:
    trial = f"/lsmdb-exp/trial-{a}"
    own_results = f".claude/projects/-{str(Path.home()).strip('/').replace('/', '-')}-lsmdb-exp-trial-{a}/"
    bad = []
    for l in (run / a / "session.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except json.JSONDecodeError:
            continue
        for c in (e.get("message") or {}).get("content", []) if e.get("type") == "assistant" else []:
            if c.get("type") != "tool_use" or c.get("name", "").startswith("mcp__"):
                continue
            text = json.dumps(c.get("input"))
            for path in re.findall(r"(?<![\w.])(?:/Users|/home|~)/[^\s\"'|;)]+", text):
                if trial not in path and own_results not in path:
                    bad.append(f"{c['name']}: {path}")
    audit.append(f"- {a}: {len(bad)} tool call(s) named a path outside its trial copy" + "".join(f"\n  - `{b}`" for b in bad[:20]))
lines += ["", "Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):", "", *audit]
judge = run / "judge" / "JUDGE.md"
lines += ["", judge.read_text() if judge.exists() else "(no judge results)", "",
          "Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md."]
(run / "RESULTS.md").write_text("\n".join(lines))
print("\n".join(lines))
PY
log "done. Results: $RUN/RESULTS.md"
