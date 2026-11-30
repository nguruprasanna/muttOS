#!/bin/bash
# Runs once, on first initialisation of the postgres data volume.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner="$MUTTOS_OWNER_USER" -v owner_pw="$MUTTOS_OWNER_PASSWORD" \
  -v app="$MUTTOS_APP_USER" -v app_pw="$MUTTOS_APP_PASSWORD" \
  -v db="$MUTTOS_DB_NAME" \
  -f /muttos-sql/create_roles.sql
