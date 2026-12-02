#!/usr/bin/env bash
# Dumps the demo server's database to backups/demo-<date>.sql.gz (kept on the server).
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p backups
out="backups/demo-$(date +%Y%m%d-%H%M).sql.gz"
docker compose -f docker-compose.demo.yml --env-file .env.demo exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" "$MUTTOS_DB_NAME"' | gzip > "$out"
chmod 600 "$out"
echo "Saved $out"
