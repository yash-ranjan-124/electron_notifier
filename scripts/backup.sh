#!/bin/sh
# Writes a compressed copy of the database. Usage: scripts/backup.sh [folder]
# The settings file holds the encryption keys and is not included: keep a copy of it elsewhere.
set -eu
folder=${1:-backups}
database=${MONGO_DATABASE:-event_notifier}
umask 077
mkdir -p "$folder"
file="$folder/$database-$(date -u +%Y%m%dT%H%M%SZ).archive.gz"

if [ -n "${MONGO_URL:-}" ]; then
  mongodump --uri="$MONGO_URL" --db="$database" --archive="$file.part" --gzip
else
  docker compose --env-file .env.production -f docker-compose.prod.yml \
    exec -T mongo mongodump --db="$database" --archive --gzip > "$file.part"
fi
mv "$file.part" "$file"
echo "$file"
