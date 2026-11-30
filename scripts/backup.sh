#!/usr/bin/env bash
# Logical PostgreSQL backup (custom format) of the local/compose database.
# Production uses managed continuous backups + WAL (see docs/backup-restore.md); this
# script is the portable fallback and the input for `make restore-test`.
# Optional: set BACKUP_GPG_RECIPIENT to encrypt the dump at rest.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

mkdir -p backups
chmod 700 backups
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="backups/muttos-${stamp}.dump"

docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$MUTTOS_DB_NAME" \
  --format=custom --no-owner --no-privileges > "$out"

if [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then
  gpg --batch --yes --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "${out}.gpg" "$out"
  shred -u "$out" 2>/dev/null || rm -f "$out"
  out="${out}.gpg"
fi
sha256sum "$out" > "${out}.sha256"
echo "Backup written: $out ($(du -h "$out" | cut -f1))"
