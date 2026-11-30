#!/usr/bin/env bash
# Creates .env from .env.example with freshly generated local secrets (never committed).
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  echo ".env already exists – leaving it unchanged."
  exit 0
fi

gen() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c "${1:-40}"; }

sed \
  -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$(gen 60)|" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(gen 32)|" \
  -e "s|^MUTTOS_OWNER_PASSWORD=.*|MUTTOS_OWNER_PASSWORD=$(gen 32)|" \
  -e "s|^MUTTOS_APP_PASSWORD=.*|MUTTOS_APP_PASSWORD=$(gen 32)|" \
  -e "s|^FIELD_ENCRYPTION_KEYS=.*|FIELD_ENCRYPTION_KEYS=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')|" \
  -e "s|^LOCAL_UID=.*|LOCAL_UID=$(id -u)|" \
  -e "s|^LOCAL_GID=.*|LOCAL_GID=$(id -g)|" \
  .env.example > .env
chmod 600 .env
echo "Created .env with generated local secrets."
