#!/usr/bin/env bash
# The system under test (Match me's backend + the website), every service sending telemetry to the local Collector.
#
#   stack/apps.sh up [name…] | down [name…] | status | logs <name>
#
# Parts, in start order:
#   slm       SLM server. SLM_SERVER_URL set (e.g. the GCP VM) -> nothing local starts; otherwise a STUB on :8095 (no model)
#   slmlab    slm-lab API (Python, FastAPI) on :8090, OpenTelemetry zero-code instrumentation
#   sink      dataset-sink (Python, Kafka consumer of matchme.interactions -> Postgres), off the request path
#   shadow    shadow-scorer (Python, Kafka consumer: candidate score head vs live), off the request path
#   gateway   match-gateway (Java 21, Spring Boot) on :8085, OpenTelemetry Java agent
#   site      the website on :8087 with Match me pointed at the gateway (a local copy; the public site is untouched)
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); H=${STACK_HOME:-$HOME/obs-stack}; L=$H/logs; R=$H/run; mkdir -p "$L" "$R"
LAB=${SLM_LAB_DIR:-$HOME/portfolio/slm-lab}; SITE_SRC=${SITE_DIR:-$HOME/portfolio/website}
JAVA=${JAVA_HOME:-/usr/local/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home}/bin/java
set -a; [ -f "$LAB/.env" ] && source "$LAB/.env"; set +a       # SLM_SERVER_TOKEN (and SLM_SERVER_URL when on GCP)
REMOTE_SLM=${SLM_SERVER_URL:-}
export SLM_SERVER_URL=${SLM_SERVER_URL:-http://127.0.0.1:8095}
ALL=(slm slmlab sink shadow gateway site)
pid_of() { cat "$R/app-$1.pid" 2>/dev/null; }
alive() { local p; p=$(pid_of "$1"); [ -n "$p" ] && kill -0 "$p" 2>/dev/null; }
wait_port() { for _ in $(seq 1 90); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 1; done; return 1; }
otel_py() { # zero-code Python instrumentation, same settings as the Java agent where they overlap
  export OTEL_SERVICE_NAME=$1 OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local \
    OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
    OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none \
    OTEL_TRACES_SAMPLER=parentbased_always_on OTEL_BSP_SCHEDULE_DELAY=1000 OTEL_METRIC_EXPORT_INTERVAL=15000 \
    OTEL_METRICS_EXEMPLAR_FILTER=trace_based OTEL_PYTHON_LOG_CORRELATION=true; }

start() {
  local n=$1
  alive "$n" && { echo "  $n already up"; return; }
  case $n in
    slm)
      if [ -n "$REMOTE_SLM" ]; then echo "  slm: using $REMOTE_SLM (nothing local)"; return; fi
      (cd "$LAB" && SLM_SERVER_MODE=stub nohup env -u VIRTUAL_ENV uv run uvicorn --app-dir serve slm_server:app \
        --host 127.0.0.1 --port 8095 --log-level warning >"$L/app-slm.log" 2>&1 & echo $! > "$R/app-slm.pid"); wait_port 8095 ;;
    slmlab)
      (cd "$LAB" && otel_py slm-lab && nohup env -u VIRTUAL_ENV uv run opentelemetry-instrument uvicorn slm_lab.api:app \
        --host 127.0.0.1 --port 8090 --log-level warning >"$L/app-slmlab.log" 2>&1 & echo $! > "$R/app-slmlab.pid"); wait_port 8090 ;;
    sink|shadow)
      role=$([ "$n" = sink ] && echo dataset-sink || echo shadow-scorer)
      (cd "$LAB" && otel_py "$role" && PGPORT=5433 PGDATABASE=matchgw PGUSER=matchgw PGPASSWORD=matchgw nohup env -u VIRTUAL_ENV \
        uv run opentelemetry-instrument python -m slm_lab.consumers "$role" >"$L/app-$n.log" 2>&1 & echo $! > "$R/app-$n.pid"); sleep 3 ;;
    gateway)
      JAR=$LAB/gateway/target/match-gateway-0.1.0.jar
      [ -f "$JAR" ] || (cd "$LAB/gateway" && JAVA_HOME=${JAVA%/bin/java} mvn -q -DskipTests package) || return 1
      DB_URL=jdbc:postgresql://127.0.0.1:5433/matchgw DB_USER=matchgw DB_PASSWORD=matchgw nohup "$JAVA" -Xms128m -Xmx384m -XX:+UseG1GC \
        -javaagent:"$H/bin/opentelemetry-javaagent.jar" -Dotel.javaagent.configuration-file="$LAB/gateway/otel-agent.properties" \
        -jar "$JAR" >"$L/app-gateway.log" 2>&1 &
      echo $! > "$R/app-gateway.pid"; wait_port 8085 ;;
    site)
      S=$H/site; rm -rf "$S"; mkdir -p "$S"
      (cd "$SITE_SRC" && cp -R index.html posts.js resume.pdf og.png "$S/" 2>/dev/null)
      sed -i '' -e 's#<meta name="match-mode" content="off">#<meta name="match-mode" content="api">#' \
        -e 's#<meta name="ask-mode" content="off">#<meta name="ask-mode" content="api">#' \
        -e 's#<meta name="slm-api" content="[^"]*">#<meta name="slm-api" content="http://127.0.0.1:8085">#' "$S/index.html"
      (cd "$S" && nohup python3 -m http.server 8087 --bind 127.0.0.1 >"$L/app-site.log" 2>&1 & echo $! > "$R/app-site.pid"); wait_port 8087 ;;
    *) echo "unknown app: $n"; return 1 ;;
  esac
  alive "$n" && echo "  $n up" || { echo "  $n FAILED (stack/apps.sh logs $n)"; return 1; }
}

stop() {
  local n=$1 p; p=$(pid_of "$n"); [ -n "$p" ] || return
  pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null
  for _ in $(seq 1 15); do kill -0 "$p" 2>/dev/null || break; sleep 1; done
  kill -0 "$p" 2>/dev/null && { pkill -KILL -P "$p" 2>/dev/null; kill -KILL "$p" 2>/dev/null; }
  rm -f "$R/app-$n.pid"; echo "  $n down"
}

cmd=${1:-status}; shift || true; parts=("$@"); [ ${#parts[@]} -gt 0 ] || parts=("${ALL[@]}")
case $cmd in
  up) for n in "${parts[@]}"; do start "$n" || break; done ;;
  down) for ((i=${#parts[@]}-1; i>=0; i--)); do stop "${parts[$i]}"; done ;;
  status) for n in "${ALL[@]}"; do
            if alive "$n"; then p=$(pid_of "$n"); m=$(ps -o rss= -p "$p" $(pgrep -P "$p" | sed 's/^/-p /') 2>/dev/null | awk '{s+=$1} END {printf "%d", s/1024}')
              printf '  %-8s up    %5s MB\n' "$n" "$m"; else printf '  %-8s down\n' "$n"; fi; done
          echo "  SLM server: $SLM_SERVER_URL" ;;
  logs) tail -n 60 "$L/app-${parts[0]}.log" ;;
  *) echo "usage: apps.sh up|down|status|logs [app…]"; exit 1 ;;
esac
