#!/usr/bin/env bash
# The small model's own server (llama.cpp), next to the service.
#
#   ./small.sh prepare   once, when the container is built: the model reads the rules and all the facts, and its memory of them is saved
#   ./small.sh           a normal start: that memory is loaded again. Reading takes a minute, loading takes a moment
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p memory
"${LLAMA:-llama}/llama-server" -m "${MODEL:-model.gguf}" --host 127.0.0.1 --port 8081 --threads "${THREADS:-$(nproc 2>/dev/null || sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || sysctl -n hw.ncpu)}" --ctx-size 28672 --parallel 2 ${GPU_LAYERS:+--n-gpu-layers $GPU_LAYERS} \
  --slot-save-path memory/ --cache-ram 0 --no-webui > /tmp/small.log 2>&1 &
until curl -fs --noproxy 127.0.0.1 http://127.0.0.1:8081/health > /dev/null; do kill -0 $! || { tail -20 /tmp/small.log; exit 1; }; sleep 0.2; done
[ "${1:-}" = prepare ] && SMALL_WAIT=${SMALL_WAIT:-1800} ${PYTHON:-python} models.py  # reading all the facts takes minutes on a laptop
for app in 0 1; do
  curl -fs --noproxy 127.0.0.1 -X POST "http://127.0.0.1:8081/slots/$app?action=$([ "${1:-}" = prepare ] && echo save || echo restore)" \
    -H 'content-type: application/json' -d "{\"filename\": \"$app.bin\"}" > /dev/null
done
[ "${1:-}" = prepare ] && kill $! || true
