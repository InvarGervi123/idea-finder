#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
export COMPOSE_PROJECT_NAME="idea-localstack-check-$$"
export IDEA_TF_STATE_DIR="$scratch/state"
export IDEA_LOCALSTACK_PORT=${IDEA_LOCALSTACK_PORT:-14566}
compose=(docker compose -f compose.yaml -f compose.localstack.yaml)
tf=(infra/terraform/tf.sh localstack)
aws=(infra/localstack/aws.sh)
cleanup() {
  local status=$?
  if (( status != 0 )); then
    "${compose[@]}" logs --tail=30 localstack localstack-gateway localstack-metrics prometheus >&2 || true
  fi
  "${compose[@]}" --profile local-aws --profile monitoring down --volumes --timeout 5
  rm -rf -- "$scratch"
  return "$status"
}
trap cleanup EXIT

"${compose[@]}" --profile monitoring up -d --wait --wait-timeout 60 localstack-gateway localstack-metrics prometheus
"${tf[@]}" init
"${tf[@]}" validate
"${tf[@]}" apply -auto-approve
"${tf[@]}" plan -detailed-exitcode

python - "$scratch/live.sqlite3" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as db:
    for table in ("results", "evidence", "snapshots"):
        db.execute(f"CREATE TABLE {table} (value TEXT)")
        db.execute(f"INSERT INTO {table} VALUES ('localstack smoke fixture')")
PY
snapshot=$(python -m idea_finder.backup --db "$scratch/live.sqlite3" --directory "$scratch" create)
backup_uri="s3://idea-finder-backups/${snapshot##*/}"
"${aws[@]}" s3 cp - "$backup_uri" < "$snapshot"
"${aws[@]}" s3 cp "$backup_uri" - > "$scratch/retrieved.sqlite3"
cmp "$snapshot" "$scratch/retrieved.sqlite3"
python -m idea_finder.backup verify "$scratch/retrieved.sqlite3"

queue=$("${aws[@]}" sqs get-queue-url --queue-name idea-finder-report-created --query QueueUrl --output text)
printf '{"fixture":"localstack"}\n' > "$scratch/report.json"
"${aws[@]}" s3 cp - s3://idea-finder-reports/smoke.json < "$scratch/report.json"
"${aws[@]}" s3 cp s3://idea-finder-reports/smoke.json - | cmp "$scratch/report.json" -
receive() {
  "${aws[@]}" sqs receive-message --queue-url "$queue" --wait-time-seconds 10 --max-number-of-messages 10
}
receipt_for_report() {
  python -c '
import json
import sys

for message in json.load(sys.stdin).get("Messages", []):
    for record in json.loads(message["Body"]).get("Records", []):
        if (
            record["eventName"].startswith("ObjectCreated:")
            and record["s3"]["bucket"]["name"] == "idea-finder-reports"
            and record["s3"]["object"]["key"] == "smoke.json"
        ):
            print(message["ReceiptHandle"])
'
}
receipt=$(receive | receipt_for_report)
# Some S3 implementations send a separate TestEvent when registering notifications.
if [[ -z "$receipt" ]]; then receipt=$(receive | receipt_for_report); fi
[[ -n "$receipt" ]]
"${aws[@]}" sqs delete-message --queue-url "$queue" --receipt-handle "$receipt"
"${aws[@]}" iam get-user-policy --user-name idea-finder-artifacts --policy-name artifact-transfer \
  --query PolicyName --output text | cmp <(printf 'artifact-transfer\n') -

"${compose[@]}" exec -T localstack python - <<'PY'
import json
from urllib.request import urlopen

with urlopen(
    "http://prometheus:9090/api/v1/query?query=idea_localstack_service_ready", timeout=5
) as response:
    metrics = json.load(response)["data"]["result"]
assert {item["metric"]["service"] for item in metrics if item["value"][1] == "1"} == {
    "iam", "s3", "sqs", "sts"
}, metrics
PY

"${aws[@]}" s3 rm "$backup_uri"
"${aws[@]}" s3 rm s3://idea-finder-reports/smoke.json
"${tf[@]}" destroy -auto-approve
echo "LocalStack apply, no-change plan, backup and report round trips, SQS notification, IAM policy, Prometheus and destroy passed."
