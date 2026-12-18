#!/usr/bin/env bash
# Unattended batch: brings the shop back up, gives prodproxy a fresh read-only logs login, then runs, with the
# symptoms-only ticket (no service named) and all three arms (plain, prodproxy, ladder), 2 trials per arm:
#   1. payment-redos   the regex-backtracking bug (cause in data only production has)
#   2. checkout-retry  the payment-pending snowball (cause visible in checkout's code)
# BATCHES="payment-redos:symptoms:2 ..." overrides the list. Results stay local under .prodproxy/experiments/.
#
#   bash examples/otel-demo/experiment/overnight.sh            # returns after a 60 s check; the rest runs in the background
#   tail -f ~/portfolio/prodproxy/.prodproxy/experiments/overnight.log
set -uo pipefail
PP="$(cd "$(dirname "$0")/../../.." && pwd)"
DEMO="$(cd "$PP/../opentelemetry-demo" && pwd)"
LOG="$PP/.prodproxy/experiments/overnight.log"
mkdir -p "$PP/.prodproxy/experiments"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "experiment/(run|overnight).sh --foreground" >/dev/null; then echo "an experiment is already running; stop it first: pkill -f experiment/"; exit 1; fi
  nohup caffeinate -i -s bash "$0" --foreground > "$LOG" 2>&1 &
  pid=$!
  sleep 60
  tail -8 "$LOG"
  kill -0 "$pid" 2>/dev/null && echo "running (pid $pid). Progress: tail -f $LOG" || { echo "stopped (see above)"; exit 1; }
  exit 0
fi

log() { echo "[$(date +%H:%M:%S)] $*"; }

log "podman machine"
podman machine start >/dev/null 2>&1 || true
podman info >/dev/null 2>&1 || { log "podman is not reachable"; exit 1; }

cd "$DEMO"
if ! git diff --quiet HEAD -- src/checkout pb; then
  git stash push -q -m "overnight: partial edits from a cut-off trial" -- src/checkout pb && log "stashed partial edits from the cut-off trial"
fi

log "starting the shop"
C=(podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml)
"${C[@]}" up -d --no-build > /dev/null 2>&1 || "${C[@]}" up -d --no-build
for i in $(seq 1 60); do
  fe=$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/ || true)
  os=$(podman port opensearch 9200 2>/dev/null | head -1)
  [ "$fe" = 200 ] && [ -n "$os" ] && break
  sleep 10
done
log "frontend: ${fe:-none}, opensearch: ${os:-none}"
[ "$fe" = 200 ] || { log "the shop did not come up"; exit 1; }

log "prodproxy logs login (fresh password, kept in this process only)"
export PRODPROXY_LOGS_PASSWORD="$(openssl rand -base64 24)"
for i in $(seq 1 30); do
  out=$(bash "$PP/examples/otel-demo/opensearch-readonly.sh" 2>&1 | grep -E "search ->|OK:" | tr '\n' ' ')
  log "logs login attempt $i: ${out:-no answer yet}"
  case "$out" in *"OK: prodproxy can read"*) break ;; esac
  sleep 20
done
log "$out"
case "$out" in *"OK: prodproxy can read"*) ;; *) log "logs login failed"; exit 1 ;; esac

log "letting traffic build up for 10 minutes (the replay copies production's recent traffic shape)"
sleep 600

batch() {  # $1 bug, $2 ticket, $3 trials per arm
  local run="$PP/.prodproxy/experiments/$(date +%Y%m%d-%H%M)-$1-$2"
  mkdir -p "$run" && ln -sfn "$run" "$PP/.prodproxy/experiments/latest"
  log "batch: bug=$1 ticket=$2 trials=$3 -> $run"
  RUN="$run" BUG="$1" TICKET="$2" TRIALS="$3" bash "$PP/examples/otel-demo/experiment/run.sh" --foreground > "$run/run.log" 2>&1
  log "batch done: $(grep -c graded "$run/run.log") graded. $(tail -1 "$run/run.log")"
}
for b in ${BATCHES:-payment-redos:symptoms:2 checkout-retry:symptoms:2}; do
  IFS=: read -r bug ticket trials <<< "$b"
  batch "$bug" "$ticket" "$trials"
done
log "all done"
