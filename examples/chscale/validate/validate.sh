#!/usr/bin/env bash
# Checks the chscale judge before the case is queued: the original must fail, a retry that keeps the 10 s deadline
# should fail, and the reference fix (short per-attempt deadline + retry on a fresh connection) must pass.
# Temporary: this folder (reference fixes) is removed once the judge is checked, so agents never find a fix here.
set -euo pipefail
PP="$HOME/portfolio/prodproxy"; V="$(cd "$(dirname "$0")" && pwd)"; OUT="$HOME/chscale-validate"
command -v go >/dev/null && command -v clickhouse >/dev/null || { echo "need go and clickhouse on PATH"; exit 1; }
for port in 9400 8400 9490 9590 8097; do lsof -nP -t -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1 && { echo "port $port is in use"; exit 1; }; done
rm -rf "$OUT"; mkdir -p "$OUT/chdata"
(cd "$OUT/chdata" && exec clickhouse server -- --tcp_port=9400 --http_port=8400 --path="$OUT/chdata/" --listen_host=127.0.0.1 \
  --logger.level=warning --logger.log="$OUT/chdata/server.log" --logger.errorlog="$OUT/chdata/error.log") > "$OUT/chdata/stdout.log" 2>&1 &
CH_PID=$!; trap 'kill $CH_PID 2>/dev/null || true' EXIT
for _ in $(seq 60); do clickhouse client --port 9400 -q "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
clickhouse client --port 9400 -q "SELECT version()" || { tail "$OUT/chdata/error.log"; exit 1; }
CH=clickhouse CH_PORT=9400 python3 "$PP/examples/chscale/judge.py" --out "$OUT" original="$PP/examples/chscale/service" retry="$V/retry" fix="$V/fix" 2>&1 | tee "$OUT/judge.out"
