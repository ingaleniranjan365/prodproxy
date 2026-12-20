#!/usr/bin/env bash
# Several LSM-DB experiments in a row, one per scenario (examples/lsmdb/scenarios/), in the background.
#
#   bash examples/lsmdb/batch.sh                                   # restart-loss (a repeat of run 1), then merge-stale
#   SCENARIOS="merge-stale merge-stale" bash examples/lsmdb/batch.sh
#   tail -f .prodproxy/lsmdb-experiments/batch.log
#
# Each run takes about 2 hours: 15 minutes of production warm-up, up to 75 minutes for the agents, then the judge.
set -euo pipefail

PP="$(cd "$(dirname "$0")/../.." && pwd)"
SCENARIOS="${SCENARIOS:-restart-loss merge-stale}"
LOG="$PP/.prodproxy/lsmdb-experiments/batch.log"
mkdir -p "$(dirname "$LOG")"

if [ "${1:-}" != "--foreground" ]; then
  if pgrep -f "examples/lsmdb/(batch|experiment).sh --foreground" >/dev/null; then
    echo "an LSM-DB experiment is already running: pkill -f examples/lsmdb/ to stop it"; exit 1
  fi
  for s in $SCENARIOS; do [ -f "$PP/examples/lsmdb/scenarios/$s.env" ] || { echo "no scenario $s"; exit 1; }; done
  nohup caffeinate -i -s bash "$0" --foreground > "$LOG" 2>&1 &
  pid=$!
  sleep 75  # the first run's checks, copies, build and production start fail fast: show them now
  tail -8 "$LOG"
  kill -0 "$pid" 2>/dev/null || { echo "the batch stopped (see above)"; exit 1; }
  echo "running $SCENARIOS (pid $pid). Progress: tail -f $LOG"
  exit 0
fi

i=0
for s in $SCENARIOS; do
  i=$((i + 1))
  RUN="$PP/.prodproxy/lsmdb-experiments/$(date +%Y%m%d-%H%M)-$s"
  mkdir -p "$RUN"
  ln -sfn "$RUN" "$PP/.prodproxy/lsmdb-experiments/latest"
  echo "[$(date +%H:%M:%S)] batch: run $i ($s) -> $RUN"
  if SCENARIO="$s" RUN="$RUN" bash "$PP/examples/lsmdb/experiment.sh" --foreground > "$RUN/run.log" 2>&1; then
    echo "[$(date +%H:%M:%S)] batch: run $i ($s) done"
    sed -n '/^| Arm/,/^$/p;/^| |/,/^$/p' "$RUN/RESULTS.md" 2>/dev/null || true
  else
    echo "[$(date +%H:%M:%S)] batch: run $i ($s) STOPPED:"
    tail -5 "$RUN/run.log"
  fi
  sleep 20
done
echo "[$(date +%H:%M:%S)] batch: all done"
