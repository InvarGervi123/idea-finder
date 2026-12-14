#!/bin/sh
set -eu
umask 077
export PGCONNECT_TIMEOUT=5
PGPASSWORD="$(cat "${PG_PASSWORD_FILE:?Set PG_PASSWORD_FILE}")"
test -n "$PGPASSWORD"
export PGPASSWORD
root=${BACKUP_ROOT:-/backups/archives}
mkdir -p "$root"
stage=
trap 'if [ -n "$stage" ]; then rm -rf -- "$stage"; fi' EXIT
trap 'exit 1' HUP INT TERM
case "${1:-}" in
  backup)
    retention=${BACKUP_RETENTION_DAYS:-7}
    case "$retention" in ''|*[!0-9]*) exit 2 ;; esac
    test "$retention" -ge 1
    stage="$(mktemp -d "$root/.stage.XXXXXXXX")"
    generation="$(date -u +%Y%m%dT%H%M%SZ)-${stage##*.}"
    pg_dump --no-password --format=custom --no-owner --no-acl --lock-wait-timeout=5s \
      --file="$stage/database.dump"
    pg_restore --list "$stage/database.dump" >/dev/null
    (cd "$stage" && sha256sum database.dump > SHA256SUMS)
    mv -T "$stage" "$root/$generation"
    stage=
    find "$root" -mindepth 1 -maxdepth 1 -type d -name '20??????T??????Z-????????' \
      -mtime "+$retention" -exec rm -rf -- {} +
    printf '%s\n' "$generation"
    ;;
  restore)
    generation="${2:?Pass a backup generation}"
    case "$generation" in
      20??????T??????Z-????????) ;;
      *) exit 2 ;;
    esac
    case "$generation" in *[!a-zA-Z0-9-]*) exit 2 ;; esac
    cd "$root/$generation"
    sha256sum --check --strict SHA256SUMS
    tables="$(psql -X -At --no-password -v ON_ERROR_STOP=1 \
      -c "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace")"
    if [ "$tables" != 0 ]; then
      echo 'Restore requires a fresh, isolated database.' >&2
      exit 1
    fi
    pg_restore --no-password --exit-on-error --single-transaction --no-owner --no-acl \
      --dbname="$PGDATABASE" database.dump
    ;;
  *) echo 'Usage: archive.sh backup | restore GENERATION' >&2; exit 2 ;;
esac
