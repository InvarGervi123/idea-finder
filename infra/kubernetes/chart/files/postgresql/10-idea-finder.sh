#!/bin/sh
# Sourced by the PostgreSQL entrypoint on an empty data directory.
export IDEA_APP_PASSWORD="$(cat "$IDEA_APP_PASSWORD_FILE")"
test -n "$IDEA_APP_PASSWORD"
psql -X --no-password --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv app_password IDEA_APP_PASSWORD
CREATE ROLE idea_app LOGIN PASSWORD :'app_password';
CREATE DATABASE ideas OWNER idea_app;
REVOKE CONNECT ON DATABASE ideas FROM PUBLIC;
SQL
unset IDEA_APP_PASSWORD
