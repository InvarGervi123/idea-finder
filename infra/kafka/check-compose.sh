#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
project="idea-kafka-${scratch##*.}"
project=${project,,}
export IDEA_FINDER_IMAGE=${IDEA_FINDER_IMAGE:-idea-finder:local}
export IDEA_KAFKA_PROVIDER=demo
export IDEA_FINDER_PORT=0
export POSTGRES_APP_PASSWORD_FILE="$scratch/app"
export POSTGRES_ADMIN_PASSWORD_FILE="$scratch/admin"
for file in "$POSTGRES_APP_PASSWORD_FILE" "$POSTGRES_ADMIN_PASSWORD_FILE"; do
  python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$file"
  chmod 0444 "$file"
done
stack=(docker compose --project-name "$project" -f compose.yaml -f compose.postgresql.yaml
       -f compose.kafka.yaml --profile kafka-ops)
cleanup() {
  local status=$?
  if (( status )); then "${stack[@]}" logs --tail=32 kafka kafka-worker kafka-topics >&2 || true; fi
  "${stack[@]}" down -v --timeout 5 >/dev/null
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"${stack[@]}" up --no-build --wait --wait-timeout 100 kafka-worker app
"${stack[@]}" run --rm -T kafka-producer produce --source sample
verify() {
  "${stack[@]}" run --rm --no-deps -T --entrypoint python kafka-worker - "$1" < infra/kafka/verify.py
}
verify integration
"${stack[@]}" exec -T app idea-finder export | python -c '
import json,sys
rows=json.load(sys.stdin)
assert sum(row["provider"] == "demo" for row in rows) == 3
'
"${stack[@]}" exec -T kafka-worker python -c '
from urllib.request import urlopen
assert b"idea_finder_kafka_events_total" in urlopen("http://127.0.0.1:8081/metrics").read()
'
worker=$("${stack[@]}" ps -q kafka-worker)
"${stack[@]}" stop -t 8 kafka
verify outage
"${stack[@]}" exec -T kafka-worker python -c '
from urllib.error import HTTPError
from urllib.request import urlopen
assert urlopen("http://127.0.0.1:8081/healthz").status == 200
try:
    urlopen("http://127.0.0.1:8081/readyz")
except HTTPError as error:
    assert error.code == 503
else:
    raise AssertionError("worker remained ready during broker outage")
'
"${stack[@]}" rm -f kafka
"${stack[@]}" up --no-deps --wait --wait-timeout 80 kafka
"${stack[@]}" up --no-recreate --wait --wait-timeout 40 kafka-worker
[[ $("${stack[@]}" ps -q kafka-worker) == "$worker" ]]
verify recovery
echo "Kafka Compose verification passed"
