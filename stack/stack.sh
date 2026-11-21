#!/usr/bin/env bash
# The local stack: infrastructure for prodproxy's test system. Native binaries (stack/fetch.sh), no containers.
#
#   stack/stack.sh up [name…]     start (all, or the named parts) in dependency order
#   stack/stack.sh down [name…]   stop
#   stack/stack.sh status         what's up, its port, its memory (RSS)
#   stack/stack.sh logs <name>    tail a part's log
#   stack/stack.sh pg-setup       (re)create the app's Postgres role and database
#
# Parts: postgres kafka jaeger otelcol prometheus grafana guard   (apps live in their repos; see apps.sh)
# Every part has a memory cap and listens on 127.0.0.1 only.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); H=${STACK_HOME:-$HOME/obs-stack}; B=$H/bin
D=$H/data; L=$H/logs; R=$H/run; mkdir -p "$D" "$L" "$R"
ALL=(postgres kafka jaeger otelcol prometheus grafana guard)
PORT=( [0]=5433 [1]=9092 [2]=16686 [3]=4318 [4]=9090 [5]=3000 [6]=9101 )
port_of() { for i in "${!ALL[@]}"; do [ "${ALL[$i]}" = "$1" ] && echo "${PORT[$i]}"; done; }
pid_of() { cat "$R/$1.pid" 2>/dev/null; }
alive() { local p; p=$(pid_of "$1"); [ -n "$p" ] && kill -0 "$p" 2>/dev/null; }
wait_port() { for _ in $(seq 1 60); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 1; done; return 1; }

pg_setup() { # the portable Postgres has no psql client: create the app's role and database from Python
  uv run --quiet --no-project --with 'psycopg[binary]' python - <<'PY'
import psycopg
with psycopg.connect("host=127.0.0.1 port=5433 user=postgres dbname=postgres", autocommit=True) as c:
    if not c.execute("select 1 from pg_roles where rolname='matchgw'").fetchone():
        c.execute("create role matchgw login password 'matchgw'")
    if not c.execute("select 1 from pg_database where datname='matchgw'").fetchone():
        c.execute("create database matchgw owner matchgw")
    print("postgres: role and database matchgw ready")
PY
}

start() {
  local n=$1
  alive "$n" && { echo "  $n already up"; return; }
  case $n in
    postgres)
      PG=$H/postgres/bin
      if [ ! -d "$D/pg" ]; then "$PG/initdb" -D "$D/pg" -U postgres --auth=trust -E UTF8 >"$L/postgres-init.log" 2>&1 || { echo "initdb failed"; return 1; }; NEWPG=1; fi
      nohup "$PG/postgres" -D "$D/pg" -p 5433 -c listen_addresses=127.0.0.1 -c unix_socket_directories="$R" \
        -c shared_buffers=64MB -c max_connections=40 -c log_min_duration_statement=500 >"$L/postgres.log" 2>&1 &
      echo $! > "$R/postgres.pid"; wait_port 5433
      if [ "${NEWPG:-}" = 1 ]; then
        pg_setup >>"$L/postgres-init.log" 2>&1
      fi ;;
    kafka)
      K=$H/kafka; CFG=$R/kafka.properties
      sed "s#__DATA__#$D#" "$HERE/config/kafka.properties" > "$CFG"
      if [ ! -f "$D/kafka/meta.properties" ]; then
        KAFKA_HEAP_OPTS="-Xmx256m" "$K/bin/kafka-storage.sh" format -t "$("$K/bin/kafka-storage.sh" random-uuid)" -c "$CFG" --standalone >"$L/kafka-format.log" 2>&1 || { echo "kafka format failed"; return 1; }
      fi
      KAFKA_HEAP_OPTS="-Xmx256m -Xms128m" LOG_DIR=$L/kafka nohup "$K/bin/kafka-server-start.sh" "$CFG" >"$L/kafka.log" 2>&1 &
      echo $! > "$R/kafka.pid"; wait_port 9092 ;;
    jaeger)
      GOMEMLIMIT=300MiB nohup "$B/jaeger" --config "$HERE/config/jaeger.yaml" >"$L/jaeger.log" 2>&1 &
      echo $! > "$R/jaeger.pid"; wait_port 16686 ;;
    otelcol)
      GOMEMLIMIT=200MiB nohup "$B/otelcol-contrib" --config "$HERE/config/otelcol.yaml" >"$L/otelcol.log" 2>&1 &
      echo $! > "$R/otelcol.pid"; wait_port 4318 ;;
    prometheus)
      GOMEMLIMIT=300MiB nohup "$B/prometheus" --config.file="$HERE/config/prometheus.yml" --storage.tsdb.path="$D/prometheus" \
        --storage.tsdb.retention.time=2d --web.listen-address=127.0.0.1:9090 --enable-feature=exemplar-storage >"$L/prometheus.log" 2>&1 &
      echo $! > "$R/prometheus.pid"; wait_port 9090 ;;
    grafana)
      G=$H/grafana; P=$R/grafana-provisioning; rm -rf "$P"; cp -R "$HERE/config/grafana/provisioning" "$P"
      sed -i '' "s#__DASHBOARDS__#$HERE/config/grafana/dashboards#" "$P/dashboards/stack.yaml"
      GF_PATHS_DATA=$D/grafana GF_PATHS_LOGS=$L/grafana GF_PATHS_PLUGINS=$D/grafana/plugins GF_PATHS_PROVISIONING=$P \
        nohup "$G/bin/grafana" server --homepath "$G" --config "$HERE/config/grafana/grafana.ini" >"$L/grafana.log" 2>&1 &
      echo $! > "$R/grafana.pid"; wait_port 3000 ;;
    guard)
      STACK_HOME=$H nohup uv run --quiet --no-project --with psutil --with prometheus-client python "$HERE/guard.py" >"$L/guard.log" 2>&1 &
      echo $! > "$R/guard.pid"; wait_port 9101 ;;
    *) echo "unknown part: $n"; return 1 ;;
  esac
  alive "$n" && echo "  $n up on :$(port_of "$n")" || { echo "  $n FAILED (stack/stack.sh logs $n)"; return 1; }
}

stop() {
  local n=$1 p; p=$(pid_of "$n")
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null || { rm -f "$R/$n.pid"; return; }
  if [ "$n" = kafka ]; then "$H/kafka/bin/kafka-server-stop.sh" >/dev/null 2>&1; fi
  pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null
  for _ in $(seq 1 20); do kill -0 "$p" 2>/dev/null || break; sleep 1; done
  kill -0 "$p" 2>/dev/null && kill -KILL "$p" 2>/dev/null
  rm -f "$R/$n.pid"; echo "  $n down"
}

rss_mb() { # total RSS of a pid and its children, MB
  local p=$1; ps -o rss= -p "$p" $(pgrep -P "$p" 2>/dev/null | sed 's/^/-p /') 2>/dev/null | awk '{s+=$1} END {printf "%d", s/1024}'; }

cmd=${1:-status}; shift || true
parts=("$@"); [ ${#parts[@]} -gt 0 ] || parts=("${ALL[@]}")
case $cmd in
  up) for n in "${parts[@]}"; do start "$n"; done ;;
  down) for ((i=${#parts[@]}-1; i>=0; i--)); do stop "${parts[$i]}"; done ;;
  status)
    total=0
    for n in "${ALL[@]}"; do
      if alive "$n"; then m=$(rss_mb "$(pid_of "$n")"); total=$((total + m)); printf '  %-11s up    :%-6s %5s MB\n' "$n" "$(port_of "$n")" "$m"
      else printf '  %-11s down\n' "$n"; fi
    done; echo "  total RSS: $total MB" ;;
  logs) tail -n 60 "$L/${parts[0]}.log" ;;
  pg-setup) pg_setup ;;
  *) echo "usage: stack.sh up|down|status|logs [part…]"; exit 1 ;;
esac
