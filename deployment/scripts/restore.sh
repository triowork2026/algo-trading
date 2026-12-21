#!/usr/bin/env bash
# Usage: restore.sh backups/algotrade_XXXX.sql.gz   (DESTRUCTIVE: replaces the database)
set -euo pipefail
[ $# -eq 1 ] || { echo "usage: $0 BACKUP.sql.gz"; exit 1; }
cd "$(dirname "$0")/../.."
set -a; . ./.env; set +a
read -r -p "This will REPLACE database $POSTGRES_DB. Type 'restore' to continue: " ok
[ "$ok" = restore ] || exit 1
docker compose stop backend strategy-worker market-worker execution-worker
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS $POSTGRES_DB" -c "CREATE DATABASE $POSTGRES_DB"
gunzip -c "$1" | docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
docker compose up -d
