#!/usr/bin/env bash
# Daily logical backup of PostgreSQL. Cron: 30 18 * * * /opt/algotrade/deployment/scripts/backup.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; . ./.env; set +a
DEST="${BACKUP_DIR:-./backups}"; mkdir -p "$DEST"
F="$DEST/algotrade_$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "$F"
chmod 600 "$F"
find "$DEST" -name 'algotrade_*.sql.gz' -mtime +"${RETENTION_DAYS:-30}" -delete
echo "backup written: $F"
