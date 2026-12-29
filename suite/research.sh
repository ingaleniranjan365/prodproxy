#!/usr/bin/env bash
# Runs one research experiment from another repository on this machine: SCENARIO is "<repo>.<experiment>", for example
# "modeltrace.first_traces", which runs experiments/first_traces.py in github.com/ingaleniranjan365/modeltrace with
# --out "$RUN". The repository is cloned once into ~/portfolio/<repo> and pulled before each run. modeltrace is now
# model-terrarium; GitHub redirects the old name, so "modeltrace.<experiment>" keeps using the existing checkout.
set -euo pipefail
[ "${1:-}" = "--foreground" ] || { echo "usage: SCENARIO=repo.experiment RUN=dir bash suite/research.sh --foreground"; exit 2; }
: "${SCENARIO:?}" "${RUN:?}"
log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "FAILED: $*"; exit 1; }
repo="${SCENARIO%%.*}"; exp="${SCENARIO#*.}"
[[ "$repo" =~ ^[a-z0-9-]+$ && "$exp" =~ ^[a-z0-9_]+$ ]] || fail "SCENARIO must look like repo.experiment, got $SCENARIO"
command -v uv >/dev/null || fail "uv is not installed (https://docs.astral.sh/uv/)"
free_gb=$(df -Pk "$HOME" | awk 'NR==2{print int($4/1048576)}')
[ "$free_gb" -ge "${RESEARCH_MIN_FREE_GB:-8}" ] || fail "only ${free_gb} GB free on this disk; free some space first (need ${RESEARCH_MIN_FREE_GB:-8})"
dir="${RESEARCH_HOME:-$HOME/portfolio}/$repo"
if [ ! -d "$dir/.git" ]; then git clone -q "https://github.com/ingaleniranjan365/$repo" "$dir" || fail "could not clone $repo"; fi
git -C "$dir" pull -q --ff-only || fail "could not update $dir"
log "$repo at $(git -C "$dir" log --oneline -1)"
cd "$dir"
uv sync -q || fail "uv sync failed in $dir"
[ -f "experiments/$exp.py" ] || fail "no experiments/$exp.py in $repo"
log "running experiments/$exp.py"
uv run python "experiments/$exp.py" --out "$RUN"
[ -f "$RUN/RESULTS.md" ] || fail "the experiment wrote no RESULTS.md"
log "done. Results: $RUN/RESULTS.md"
