#!/usr/bin/env bash
# PgBouncer with production's settings for the ledger API (node-postgres #2327): transaction pooling, a small server
# pool, and no tracking of protocol-level prepared statements (max_prepared_statements = 0).
#   bouncer.sh LISTEN_PORT UPSTREAM_PORT       runs in the foreground until stopped
set -euo pipefail
LISTEN="$1" UPSTREAM="$2"
command -v pgbouncer >/dev/null || { echo "pgbouncer is not installed (macOS: brew install pgbouncer)"; exit 1; }
D="$(mktemp -d "${TMPDIR:-/tmp}/pgbouncer-$LISTEN-XXXX")"
chmod 755 "$D"
printf '"postgres" ""\n' > "$D/userlist.txt"
cat > "$D/pgbouncer.ini" <<INI
[databases]
* = host=127.0.0.1 port=$UPSTREAM

[pgbouncer]
listen_addr = 127.0.0.1
listen_port = $LISTEN
unix_socket_dir =
auth_type = trust
auth_file = $D/userlist.txt
pool_mode = transaction
default_pool_size = 3
max_client_conn = 200
max_prepared_statements = 0
ignore_startup_parameters = extra_float_digits
INI
chmod 644 "$D"/*
if [ "$(id -u)" = 0 ]; then exec pgbouncer -u "$(id -un postgres 2>/dev/null || echo nobody)" "$D/pgbouncer.ini"; fi
exec pgbouncer "$D/pgbouncer.ini"
