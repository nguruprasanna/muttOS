#!/usr/bin/env bash
# Restores the newest backup into a scratch database and verifies it against the live
# database: same tables, same row counts, and the security objects (RLS, policies,
# audit trigger, tenant functions) present. A backup is only trusted once this passes.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

latest="$(ls -1t backups/muttos-*.dump 2>/dev/null | head -1 || true)"
if [[ -z "$latest" ]]; then
  echo "No backup found – running one first."
  ./scripts/backup.sh
  latest="$(ls -1t backups/muttos-*.dump | head -1)"
fi
sha256sum --check --quiet "${latest}.sha256"

scratch="muttos_restore_test"
psql_su() { docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -qAt "$@"; }

psql_su -d postgres -c "DROP DATABASE IF EXISTS ${scratch}"
psql_su -d postgres -c "CREATE DATABASE ${scratch} OWNER ${MUTTOS_OWNER_USER}"
trap 'psql_su -d postgres -c "DROP DATABASE IF EXISTS ${scratch}" >/dev/null' EXIT

docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$scratch" \
  --no-owner --role="$MUTTOS_OWNER_USER" --exit-on-error < "$latest"

count_sql="SELECT string_agg(format('%s=%s', t, (xpath('/row/c/text()',
  query_to_xml(format('SELECT count(*) AS c FROM %I', t), false, true, '')))[1]::text), ' ' ORDER BY t)
  FROM unnest(ARRAY(SELECT tablename FROM pg_tables WHERE schemaname='public')) AS t"
security_sql="SELECT (SELECT count(*) FROM pg_class WHERE relrowsecurity AND relnamespace='public'::regnamespace)
  || ' rls_tables, ' || (SELECT count(*) FROM pg_policies WHERE schemaname='public') || ' policies, '
  || (SELECT count(*) FROM pg_trigger WHERE tgname='audit_event_immutable') || ' audit_trigger, '
  || (SELECT count(*) FROM pg_proc WHERE proname IN ('app_current_tenant','app_current_user')) || ' functions'"

live_counts="$(psql_su -d "$MUTTOS_DB_NAME" -c "$count_sql")"
restored_counts="$(psql_su -d "$scratch" -c "$count_sql")"
live_sec="$(psql_su -d "$MUTTOS_DB_NAME" -c "$security_sql")"
restored_sec="$(psql_su -d "$scratch" -c "$security_sql")"

echo "backup:   $latest"
echo "security: live [$live_sec] restored [$restored_sec]"
if [[ "$live_counts" != "$restored_counts" || "$live_sec" != "$restored_sec" ]]; then
  echo "RESTORE TEST FAILED"
  diff <(tr ' ' '\n' <<<"$live_counts") <(tr ' ' '\n' <<<"$restored_counts") || true
  exit 1
fi
echo "rows:     $(tr ' ' '\n' <<<"$restored_counts" | wc -l) tables match"
echo "RESTORE TEST PASSED"
