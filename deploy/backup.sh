#!/usr/bin/env sh
set -eu
stamp=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p /backups
pg_dump --format=custom --host="${POSTGRES_HOST:-db}" --username="$POSTGRES_USER" "$POSTGRES_DB" > "/backups/panvault-$stamp.dump"
find /backups -type f -name 'panvault-*.dump' -mtime +14 -delete
