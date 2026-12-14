#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
project=${scratch##*.}
export GRAFANA_PASSWORD_FILE="$scratch/grafana-password"
openssl rand -hex 16 > "$GRAFANA_PASSWORD_FILE"
chmod 644 "$GRAFANA_PASSWORD_FILE"
export IDEA_FINDER_TRACE_SAMPLE_RATIO=1 IDEA_FINDER_TRUST_TRACEPARENT=1
export IDEA_FINDER_PORT=0 JAEGER_PORT=0 GRAFANA_PORT=0
export IDEA_SYSLOG_PORT
IDEA_SYSLOG_PORT=$(python3 -c 'import socket; s=socket.socket(type=socket.SOCK_DGRAM); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
compose=(docker compose --env-file .env.example -p "idea-logging-${project,,}"
  -f compose.yaml -f compose.tracing.yaml -f compose.logging.yaml --profile monitoring)
# Optional local override for reusing a cached application image with a source bind.
if [[ $# == 1 ]]; then compose+=(-f "$1"); fi
cleanup() {
  local result=$?
  if (( result )); then
    "${compose[@]}" logs --tail=15 idea-loki idea-alloy grafana >&2 || true
  fi
  "${compose[@]}" down -v --timeout 5 >&2
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"${compose[@]}" up -d --no-build --wait --wait-timeout 65 idea-loki idea-alloy
"${compose[@]}" up -d --no-build --wait --wait-timeout 65 app idea-otel-collector idea-jaeger grafana
app="http://$("${compose[@]}" port app 8000)"
grafana="http://$("${compose[@]}" port grafana 3000)"
jaeger="http://$("${compose[@]}" port idea-jaeger 16686)"
python3 infra/logging/verify.py "$app" "$grafana" "$jaeger"
"${compose[@]}" stop -t 3 idea-loki idea-alloy
curl --max-time 4 -fsS "$app/?during=logging-outage" > /dev/null
curl --max-time 4 -fsS "$app/readyz" > /dev/null
"${compose[@]}" start --wait --wait-timeout 65 idea-loki idea-alloy
python3 infra/logging/verify.py "$app" "$grafana" "$jaeger" --recovered
