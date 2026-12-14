#!/bin/sh
# Replaces the database with a backup. Stop the api and worker first.
# Usage: scripts/restore.sh backups/event_notifier-....archive.gz
set -eu
file=${1:?give the backup file}
database=${MONGO_DATABASE:-event_notifier}
printf 'This replaces the data in "%s". Type the database name to continue: ' "$database"
read -r answer
[ "$answer" = "$database" ] || { echo "Nothing was changed."; exit 1; }

if [ -n "${MONGO_URL:-}" ]; then
  mongorestore --uri="$MONGO_URL" --nsInclude="$database.*" --drop --archive="$file" --gzip
else
  docker compose --env-file .env.production -f docker-compose.prod.yml \
    exec -T mongo mongorestore --nsInclude="$database.*" --drop --archive --gzip < "$file"
fi
