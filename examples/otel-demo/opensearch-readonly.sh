#!/usr/bin/env bash
# Gives prodproxy its own read-only login to the shop's OpenSearch: it can search the log indexes (otel-logs-*) and
# nothing else. Run once after the shop is up (the fork's prodproxy-demo branch runs OpenSearch with security on).
#
#   export PRODPROXY_LOGS_PASSWORD="$(openssl rand -base64 24)"   # keep this in your shell; prodproxy reads it from there
#   bash examples/otel-demo/opensearch-readonly.sh
set -euo pipefail
: "${PRODPROXY_LOGS_PASSWORD:?first run: export PRODPROXY_LOGS_PASSWORD=\"\$(openssl rand -base64 24)\"}"
PP="$(cd "$(dirname "$0")/../.." && pwd)"
DEMO="${DEMO:-$(cd "$PP/../opentelemetry-demo" && pwd)}"
RUNTIME="${RUNTIME:-podman}"
ADMIN_PW="$(grep '^OPENSEARCH_ADMIN_PASSWORD=' "$DEMO/.env" | cut -d= -f2-)"
[ -n "$ADMIN_PW" ] || { echo "OPENSEARCH_ADMIN_PASSWORD not found in $DEMO/.env: is this the fork's prodproxy-demo branch?"; exit 1; }
HOST="127.0.0.1:$("$RUNTIME" port opensearch 9200 | head -1 | sed 's/.*://')"

admin() {  # $1 method, $2 path, $3 body
  curl -sk --max-time 30 -u "admin:$ADMIN_PW" -H 'Content-Type: application/json' -X "$1" "https://$HOST/$2" ${3:+-d "$3"}; echo
}
# The role: read the log indexes, plus the read-only cluster actions a search needs. No write, delete or admin actions.
admin PUT _plugins/_security/api/roles/prodproxy_logs_reader \
  '{"cluster_permissions":["cluster_composite_ops_ro"],"index_permissions":[{"index_patterns":["otel-logs-*"],"allowed_actions":["read"]}]}'
admin PUT _plugins/_security/api/internalusers/prodproxy \
  "$(python3 -c 'import json,os; print(json.dumps({"password": os.environ["PRODPROXY_LOGS_PASSWORD"], "description": "prodproxy: read-only access to the log indexes"}))')"
admin PUT _plugins/_security/api/rolesmapping/prodproxy_logs_reader '{"users":["prodproxy"]}'

# Check it the way prodproxy will: a search works, a write is refused.
as_pp() { curl -sk --max-time 30 -o /dev/null -w '%{http_code}' -u "prodproxy:$PRODPROXY_LOGS_PASSWORD" -H 'Content-Type: application/json' -X POST "https://$HOST/$1" -d "$2"; }
search=$(as_pp 'otel-logs-*/_search' '{"size":0}')
write=$(as_pp 'otel-logs-*/_delete_by_query' '{"query":{"ids":{"values":["prodproxy-read-only-probe"]}}}')
echo "prodproxy login: search -> $search (want 200), delete -> $write (want 403)"
[ "$search" = 200 ] && [ "$write" = 403 ] && echo "OK: prodproxy can read the logs and cannot change them." || { echo "Not as expected; see the responses above."; exit 1; }
