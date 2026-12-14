#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
project="idea-pg-${scratch##*.}"
project=${project,,}
export IDEA_FINDER_PORT=0
export IDEA_FINDER_IMAGE=${IDEA_FINDER_IMAGE:-idea-finder:local}
export POSTGRES_APP_PASSWORD_FILE="$scratch/app"
export POSTGRES_ADMIN_PASSWORD_FILE="$scratch/admin"
for file in "$POSTGRES_APP_PASSWORD_FILE" "$POSTGRES_ADMIN_PASSWORD_FILE"; do
  python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$file"
  chmod 0444 "$file"
done
cat > "$scratch/check.yaml" <<'YAML'
services:
  postgres:
    networks: [default, database]
    ports: ["127.0.0.1::5432"]
YAML
stack=(docker compose --profile pg-ops --project-name "$project" -f compose.yaml -f compose.postgresql.yaml -f "$scratch/check.yaml")
cleanup() {
  local status=$?
  if (( status )); then "${stack[@]}" logs --tail=35 app postgres >&2 || true; fi
  "${stack[@]}" down -v --timeout 5 >/dev/null
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"${stack[@]}" up --no-build --wait --wait-timeout 75 app
db_port=$("${stack[@]}" port postgres 5432)
db_port=${db_port##*:}
url="http://$("${stack[@]}" port app 8000)"
IDEA_FINDER_TEST_POSTGRES="host=127.0.0.1 port=$db_port dbname=ideas user=idea_app sslmode=disable" \
  python -m pytest -q tests/test_postgresql.py
"${stack[@]}" exec -T app idea-finder export > "$scratch/before.json"
python -c 'import json,sys; assert len(json.load(sys.stdin)) == 3' < "$scratch/before.json"
curl --max-time 4 -fsS "$url/metrics" > "$scratch/metrics"
grep -q 'idea_finder_postgresql_pool_limit 4.0' "$scratch/metrics"
grep -q 'idea_finder_data_quality_latest_accepted_records 4.0' "$scratch/metrics"

generation=$("${stack[@]}" run --rm -T postgres-archive backup)
"${stack[@]}" exec -T postgres createdb -U postgres --owner=idea_app ideas_restored
"${stack[@]}" run --rm -T -e PGDATABASE=ideas_restored postgres-archive restore "$generation"
if "${stack[@]}" run --rm -T -e PGDATABASE=ideas_restored postgres-archive restore "$generation"; then
  echo 'Restore accepted an already populated target.' >&2
  exit 1
fi
"${stack[@]}" exec -T app python - <<'PY'
import os
from pathlib import Path

import psycopg
from psycopg import sql

base = os.environ["IDEA_FINDER_PG_DSN"]
password = Path(os.environ["IDEA_FINDER_PG_PASSWORD_FILE"]).read_text().strip()
with (
    psycopg.connect(base, password=password) as source,
    psycopg.connect(base, password=password, dbname="ideas_restored") as restored,
):
    for table in (
        "results", "snapshots", "evidence", "data_quality_batches",
        "validated_posts", "stream_receipts", "schema_migrations", "data_quality_batches_sequence_seq",
    ):
        columns = sql.SQL("last_value, is_called" if table.endswith("_seq") else "*")
        order = sql.SQL("1" if table == "schema_migrations" else "1, 2")
        query = sql.SQL("SELECT {} FROM {} ORDER BY {}").format(
            columns, sql.Identifier(table), order
        )
        assert source.execute(query).fetchall() == restored.execute(query).fetchall(), table
print("Restored rows, schema history and identity sequence match")
PY

app_id=$("${stack[@]}" ps -q app)
"${stack[@]}" stop -t 5 postgres
[[ $(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$url/readyz") == 503 ]]
[[ $(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$url/") == 503 ]]
curl --max-time 5 -fsS "$url/healthz"
curl --max-time 5 -fsS "$url/metrics" | grep 'idea_finder_data_quality_readable 0.0'
"${stack[@]}" rm -f postgres
"${stack[@]}" up --no-deps --wait --wait-timeout 45 postgres
# Docker health transitions can lag a recovered database by one probe interval.
"${stack[@]}" up --no-recreate --wait --wait-timeout 30 app
[[ $("${stack[@]}" ps -q app) == "$app_id" ]]
curl --max-time 5 -fsS "$url/readyz"
"${stack[@]}" exec -T app idea-finder export | cmp "$scratch/before.json" -
echo "PostgreSQL outage recovery and persistence passed"
