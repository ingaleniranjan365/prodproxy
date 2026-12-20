#!/usr/bin/env bash
# The orders API's three processes together, for prodproxy's replica: stopping this script stops all three.
set -u
pids=()
trap 'kill "${pids[@]}" 2>/dev/null; exit 0' TERM INT EXIT
node warehouse.js & pids+=($!)
node sync.js & pids+=($!)
node server.js & pids+=($!)
wait
