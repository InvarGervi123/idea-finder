#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
if [[ $# == 2 ]]; then
  kube=(kubectl --context "$1" -n "$2")
  release=$2
  pids=()
  cleanup() {
    if (( ${#pids[@]} )); then kill "${pids[@]}" 2>/dev/null || true; fi
    rm -rf -- "$scratch"
  }
  trap cleanup EXIT
  for workload in "$release-app" idea-otel-collector idea-jaeger; do
    "${kube[@]}" rollout status "deployment/$workload" --timeout=150s
  done
  "${kube[@]}" port-forward "svc/$release-app" :8000 > "$scratch/app" 2>&1 &
  pids+=("$!")
  "${kube[@]}" port-forward svc/idea-jaeger :16686 > "$scratch/jaeger" 2>&1 &
  pids+=("$!")
  for _ in {1..40}; do
    app=$(sed -n 's/^Forwarding from \(127\.0\.0\.1:[0-9]*\).*/\1/p' "$scratch/app")
    jaeger=$(sed -n 's/^Forwarding from \(127\.0\.0\.1:[0-9]*\).*/\1/p' "$scratch/jaeger")
    if [[ -n $app && -n $jaeger ]]; then break; fi
    sleep 0.5
  done
  "${kube[@]}" exec -i "deployment/$release-app" -- python - \
    < infra/tracing/workload.py > "$scratch/workload.json"
  python3 infra/tracing/verify.py "http://${app:?}" --jaeger "http://${jaeger:?}" \
    --workload "$scratch/workload.json"
  exit
fi
[[ $# == 0 ]] || { echo "Usage: $0 [KIND_CONTEXT NAMESPACE_AND_HELM_RELEASE]" >&2; exit 2; }
export IDEA_FINDER_TRACE_SAMPLE_RATIO=1 IDEA_FINDER_TRUST_TRACEPARENT=1
export IDEA_FINDER_PORT=0 JAEGER_PORT=0
project=${scratch##*.}
compose=(docker compose --env-file .env.example -p "idea-tracing-${project,,}"
  -f compose.yaml -f compose.tracing.yaml)
cleanup() {
  local result=$?
  if (( result )); then
    if [[ -s $scratch/outage.log ]]; then tail -30 "$scratch/outage.log" >&2; fi
    "${compose[@]}" logs --tail=25 >&2 || true
  fi
  "${compose[@]}" down -v --timeout 5 >&2
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"${compose[@]}" up --no-build -d app idea-otel-collector idea-jaeger
app="http://$("${compose[@]}" port app 8000)"
jaeger="http://$("${compose[@]}" port idea-jaeger 16686)"
wait_http() {
  for _ in {1..40}; do
    if curl --max-time 2 -fsS "$1" >/dev/null 2>&1; then return; fi
    sleep 0.5
  done
  echo "HTTP endpoint unavailable at $1" >&2
  return 1
}
wait_http "$app/readyz"
wait_http "$jaeger/api/v3/services"
"${compose[@]}" exec -T app python - < infra/tracing/workload.py > "$scratch/workload.json"
python3 infra/tracing/verify.py "$app" --jaeger "$jaeger" --workload "$scratch/workload.json"
"${compose[@]}" stop -t 3 idea-otel-collector
python3 infra/tracing/verify.py "$app"
timeout 12 "${compose[@]}" exec -T app idea-finder ingest --provider demo \
  2> "$scratch/outage.log"
timeout 8 "${compose[@]}" exec -T app idea-finder export > "$scratch/export.json"
python3 -c 'import json,sys; assert len(json.load(sys.stdin)) == 3' < "$scratch/export.json"
curl --max-time 3 -fsS "$app/metrics" > "$scratch/metrics"
grep -q 'idea_finder_http_requests_total' "$scratch/metrics"
echo "Collector stopped: dashboard, ingestion, persisted results and Prometheus metrics passed"
"${compose[@]}" start idea-otel-collector
# Wait for the receiver before the final one-shot request.
"${compose[@]}" exec -T app python - <<'PY'
import socket
import time

deadline = time.monotonic() + 20
while True:
    try:
        with socket.create_connection(("idea-otel-collector", 4318), timeout=1):
            break
    except OSError:
        if time.monotonic() >= deadline:
            raise
        time.sleep(0.3)
PY
python3 infra/tracing/verify.py "$app" --jaeger "$jaeger"
