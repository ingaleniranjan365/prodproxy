#!/bin/sh
# Secrets arrive as files (Secret Manager via the CSI driver): load NAME from NAME_FILE.
for v in DB_PASSWORD IP_SALT; do
  f=$(eval echo "\${${v}_FILE:-}"); [ -n "$f" ] && [ -f "$f" ] && export "$v=$(cat "$f")"
done
exec java $JAVA_OPTS -javaagent:/app/otel.jar -Dotel.javaagent.configuration-file=/app/otel-agent.properties -jar /app/app.jar
