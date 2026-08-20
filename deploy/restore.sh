#!/usr/bin/env sh
set -eu
if [ "$#" -ne 1 ]; then echo "usage: restore.sh /backups/panvault-TIMESTAMP.dump" >&2; exit 2; fi
case "$1" in /backups/panvault-*.dump) ;; *) echo "backup path must be under /backups" >&2; exit 2;; esac
pg_restore --clean --if-exists --no-owner --host="${POSTGRES_HOST:-db}" --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" "$1"
