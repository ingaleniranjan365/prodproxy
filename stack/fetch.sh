#!/usr/bin/env bash
# Download the stack's native binaries into $STACK_HOME (default ~/obs-stack), verifying checksums where the project
# publishes them. Idempotent: anything already in place is skipped.
set -euo pipefail
cd "$(dirname "$0")"; source versions.env
H=${STACK_HOME:-$HOME/obs-stack}; DL=$H/dl; BIN=$H/bin; mkdir -p "$DL" "$BIN"
get() { [ -s "$DL/$2" ] || { echo "↓ $2"; curl -fsSL "$1" -o "$DL/$2.part" && mv "$DL/$2.part" "$DL/$2"; }; }
check() { # file expected-sha256
  got=$(shasum -a 256 "$DL/$1" | cut -d' ' -f1); [ "$got" = "$2" ] || { echo "CHECKSUM MISMATCH for $1"; rm -f "$DL/$1"; exit 1; }; echo "✓ $1"; }
GH=https://github.com

f=otelcol-contrib_${OTELCOL_VERSION}_darwin_amd64.tar.gz
get "$GH/open-telemetry/opentelemetry-collector-releases/releases/download/v$OTELCOL_VERSION/$f" "$f"
check "$f" "$(curl -fsSL "$GH/open-telemetry/opentelemetry-collector-releases/releases/download/v$OTELCOL_VERSION/$f.sha256" | cut -d' ' -f1)"
[ -x "$BIN/otelcol-contrib" ] || tar xzf "$DL/$f" -C "$BIN" otelcol-contrib

f=prometheus-$PROMETHEUS_VERSION.darwin-amd64.tar.gz
get "$GH/prometheus/prometheus/releases/download/v$PROMETHEUS_VERSION/$f" "$f"
check "$f" "$(curl -fsSL "$GH/prometheus/prometheus/releases/download/v$PROMETHEUS_VERSION/sha256sums.txt" | grep " $f\$" | cut -d' ' -f1)"
[ -x "$BIN/prometheus" ] || { tar xzf "$DL/$f" -C "$DL"; cp "$DL/prometheus-$PROMETHEUS_VERSION.darwin-amd64/prometheus" "$DL/prometheus-$PROMETHEUS_VERSION.darwin-amd64/promtool" "$BIN/"; }

f=jaeger-$JAEGER_VERSION-darwin-amd64.tar.gz
get "$GH/jaegertracing/jaeger/releases/download/v$JAEGER_VERSION/$f" "$f"
# Jaeger publishes checksums of the extracted binaries, not of the archive
if [ ! -x "$BIN/jaeger" ]; then
  tar xzf "$DL/$f" -C "$DL"; J=$DL/jaeger-$JAEGER_VERSION-darwin-amd64/jaeger
  want=$(curl -fsSL "$GH/jaegertracing/jaeger/releases/download/v$JAEGER_VERSION/jaeger-$JAEGER_VERSION-darwin-amd64.sha256sum.txt" | grep '/jaeger$' | cut -d' ' -f1)
  [ "$(shasum -a 256 "$J" | cut -d' ' -f1)" = "$want" ] && echo "✓ jaeger binary" || { echo "CHECKSUM MISMATCH for jaeger"; exit 1; }
  cp "$J" "$BIN/jaeger"
fi

f=grafana-$GRAFANA_VERSION.darwin-amd64.tar.gz
get "https://dl.grafana.com/oss/release/$f" "$f"
check "$f" "$(curl -fsSL "https://dl.grafana.com/oss/release/$f.sha256" | tr -d ' \n')"
[ -d "$H/grafana" ] || { tar xzf "$DL/$f" -C "$DL"; mv "$DL"/grafana-v*"$GRAFANA_VERSION"* "$H/grafana" 2>/dev/null || mv "$DL/grafana-$GRAFANA_VERSION" "$H/grafana"; }

f=kafka_2.13-$KAFKA_VERSION.tgz
get "https://downloads.apache.org/kafka/$KAFKA_VERSION/$f" "$f"
want=$(curl -fsSL "https://downloads.apache.org/kafka/$KAFKA_VERSION/$f.sha512" | tr -d ' \n' | sed 's/.*://' | tr 'A-F' 'a-f')
[ "$(shasum -a 512 "$DL/$f" | cut -d' ' -f1)" = "$want" ] && echo "✓ $f" || { echo "CHECKSUM MISMATCH for $f"; exit 1; }
[ -d "$H/kafka" ] || { tar xzf "$DL/$f" -C "$DL"; mv "$DL/kafka_2.13-$KAFKA_VERSION" "$H/kafka"; }

f=embedded-postgres-binaries-darwin-amd64-$POSTGRES_VERSION.jar
M=https://repo1.maven.org/maven2/io/zonky/test/postgres/embedded-postgres-binaries-darwin-amd64/$POSTGRES_VERSION
get "$M/$f" "$f"
[ "$(shasum -a 1 "$DL/$f" | cut -d' ' -f1)" = "$(curl -fsSL "$M/$f.sha1" | tr -d ' \n')" ] && echo "✓ $f" || { echo "CHECKSUM MISMATCH for $f"; exit 1; }
[ -x "$H/postgres/bin/postgres" ] || { mkdir -p "$H/postgres"; (cd "$DL" && unzip -o -q "$f" '*.txz' -d pg) && tar xJf "$DL"/pg/*.txz -C "$H/postgres"; }

f=opentelemetry-javaagent-$OTEL_JAVAAGENT_VERSION.jar
M=https://repo1.maven.org/maven2/io/opentelemetry/javaagent/opentelemetry-javaagent/$OTEL_JAVAAGENT_VERSION
get "$M/opentelemetry-javaagent-$OTEL_JAVAAGENT_VERSION.jar" "$f"
[ "$(shasum -a 1 "$DL/$f" | cut -d' ' -f1)" = "$(curl -fsSL "$M/opentelemetry-javaagent-$OTEL_JAVAAGENT_VERSION.jar.sha1" | tr -d ' \n')" ] && echo "✓ $f" || { echo "CHECKSUM MISMATCH for $f"; exit 1; }
cp "$DL/$f" "$BIN/opentelemetry-javaagent.jar"

echo "all binaries in $H"; du -sh "$H"
