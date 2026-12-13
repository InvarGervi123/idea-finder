#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if (( $# > 1 )) || { (( $# == 1 )) && [[ $1 != --build ]]; }; then
  echo "Usage: $0 [--build]" >&2
  exit 2
fi

scratch=$(mktemp -d)
project="idea-finder-smoke-${scratch##*.}"
export IDEA_FINDER_PORT=0 GRAFANA_PORT=0
export GRAFANA_PASSWORD_FILE="$scratch/grafana_password"
# The isolated test directory protects the file on the host. Grafana reads it as UID 472.
python -c 'import secrets; print(secrets.token_urlsafe(24))' > "$GRAFANA_PASSWORD_FILE"
chmod 0444 "$GRAFANA_PASSWORD_FILE"
compose=(docker compose --env-file .env.example --project-name "${project,,}" --profile monitoring)
cleanup() {
  local status=$?
  if (( status != 0 )); then "${compose[@]}" logs --tail=40 >&2 || true; fi
  "${compose[@]}" down --volumes --remove-orphans >/dev/null
  rm -rf -- "$scratch"
  return "$status"
}
trap cleanup EXIT

if (( $# )); then "${compose[@]}" build app; fi
"${compose[@]}" up --detach --wait --wait-timeout 180 --no-build
"${compose[@]}" exec -T app python - <<'PYISOLATION'
import os
import tempfile
from pathlib import Path

status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
assert os.getuid() == 10001
assert status["NoNewPrivs"].strip() == "1"
for field in ("CapEff", "CapPrm", "CapBnd"):
    assert int(status[field], 16) == 0
root_mount = next(line.split() for line in Path("/proc/self/mountinfo").read_text().splitlines()
                  if line.split()[4] == "/")
assert "ro" in root_mount[5].split(",")
assert not Path("/var/run/docker.sock").exists()
with tempfile.TemporaryFile(dir=Path(os.environ["IDEA_FINDER_DB"]).parent) as scratch:
    assert scratch.write(b"volume write probe") == 18
print("App runtime isolation verified")
PYISOLATION
"${compose[@]}" exec -T app idea-finder ingest --provider demo
"${compose[@]}" exec -T app python -m idea_finder.operations probe
"${compose[@]}" exec -T app python - <<'PYOLLAMA'
import json
import os
from urllib.request import urlopen

with urlopen(os.environ["OLLAMA_BASE_URL"] + "/api/tags", timeout=5) as response:
    assert isinstance(json.load(response)["models"], list)
PYOLLAMA
quality_snapshot() {
  "${compose[@]}" exec -T app python - <<'PYQUALITY'
import json
import os
import sqlite3

with sqlite3.connect(os.environ["IDEA_FINDER_DB"]) as conn:
    reports = conn.execute("SELECT report FROM data_quality_batches").fetchall()
    records = conn.execute("SELECT payload FROM validated_posts ORDER BY source_row").fetchall()
assert len(reports) == 1 and len(records) == 4
assert json.loads(reports[0][0])["accepted_records"] == 4
print(json.dumps({"reports": reports, "records": records}, sort_keys=True))
PYQUALITY
}
"${compose[@]}" exec -T app python - <<'PYSAMPLE'
from pathlib import Path
from shutil import copyfile

from idea_finder.scrapers import sample

copyfile(Path(sample.__file__).with_name("sample.json"), "/tmp/quality-smoke.json")
PYSAMPLE
"${compose[@]}" exec -T app python -m idea_finder.data_quality /tmp/quality-smoke.json \
  --root /var/lib/idea-finder --gate
quality_snapshot > "$scratch/quality-before.json"
app_address=$("${compose[@]}" port app 8000)
grafana_address=$("${compose[@]}" port grafana 3000)
curl --fail --silent --show-error "http://$app_address/?lang=he&q=smoke-private-query" >/dev/null
curl --fail --silent --show-error "http://$app_address/metrics" > "$scratch/metrics"
grep -qx 'idea_finder_data_quality_latest_accepted_records 4.0' "$scratch/metrics"
grep -q '^idea_finder_http_requests_total{route="/",status="200"}' "$scratch/metrics"
"${compose[@]}" logs --no-log-prefix app > "$scratch/app.log"
python - "$scratch/app.log" <<'PYLOG'
import json
import sys
from pathlib import Path

records = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
assert any(record["message"] == "http_request" for record in records)
assert all("smoke-private-query" not in str(record) for record in records)
PYLOG
"${compose[@]}" exec -T prometheus promtool check config /etc/prometheus/prometheus.yml

# Check Grafana provisioning and wait for an actual successful Prometheus scrape.
cat > "$scratch/netrc" <<NETRC
machine 127.0.0.1 login admin password $(cat "$GRAFANA_PASSWORD_FILE")
NETRC
chmod 0600 "$scratch/netrc"
curl --fail --silent --show-error --retry 12 --retry-all-errors --retry-delay 2 \
  --netrc-file "$scratch/netrc" "http://$grafana_address/api/dashboards/uid/idea-finder" >/dev/null
for attempt in {1..12}; do
  if curl --fail --silent --show-error --netrc-file "$scratch/netrc" \
    --get --data-urlencode 'query=idea_finder_data_quality_latest_accepted_records{job="idea-finder"}' \
    "http://$grafana_address/api/datasources/proxy/uid/prometheus/api/v1/query" \
    | python -c '
import json
import sys

samples = json.load(sys.stdin)["data"]["result"]
sys.exit(not any(sample["value"][1] == "4" for sample in samples))
'; then
    break
  fi
  if (( attempt == 12 )); then exit 1; fi
  sleep 2
done

snapshot=$("${compose[@]}" run --rm -T --no-deps backup create)
"${compose[@]}" run --rm -T --no-deps backup verify "$snapshot"
"${compose[@]}" exec -T app idea-finder export > "$scratch/before.json"
"${compose[@]}" stop app
"${compose[@]}" run --rm -T --no-deps backup restore --offline "$snapshot"
"${compose[@]}" up --detach --no-build --wait app
"${compose[@]}" exec -T app idea-finder export > "$scratch/after.json"
cmp "$scratch/before.json" "$scratch/after.json"
quality_snapshot > "$scratch/quality-after.json"
cmp "$scratch/quality-before.json" "$scratch/quality-after.json"
echo "Compose data quality, monitoring and SQLite restore passed"
