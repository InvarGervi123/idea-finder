# Local AWS with LocalStack

Use this opt-in Compose overlay for SQLite backup copies, report artifacts and
report-created events. The existing app, backup and restore commands, Kubernetes
Terraform roots, PostgreSQL and Kafka workflows keep their own entry points.

LocalStack consolidated its supported images in March 2026. The current image
requires an account and token, including on the free non-commercial Hobby plan.
This overlay pins the archived Community distribution, released under
Apache-2.0. It starts without an account, token, subscription or AWS credentials.
The archive is frozen and receives no security maintenance. Keep it confined to
local development and disposable CI.

- [LocalStack migration announcement](https://blog.localstack.cloud/localstack-single-image-next-steps/)
- [Community source and license](https://github.com/localstack/localstack)
- [Current LocalStack pricing and free-plan terms](https://www.localstack.cloud/pricing)
- [IAM configuration and edition requirements](https://docs.localstack.cloud/aws/customization/configuration-options/#iam)

## Start and provision

Use Docker Compose and Terraform 1.15.9 from the repository root.

```bash
export IDEA_TF_STATE_DIR="$(mktemp -d)"
docker compose -f compose.yaml -f compose.localstack.yaml up -d --wait localstack-gateway
infra/terraform/tf.sh localstack init
infra/terraform/tf.sh localstack apply
```

Set `IDEA_LOCALSTACK_PORT` before starting if host port 4566 is occupied. Use
the same port and private state directory for all Terraform operations on this
instance. The root reuses the existing Terraform runner and local state layout.
The Kubernetes modules manage Kubernetes resources and have no AWS dependencies.

The emulator runs on an internal Docker network. A TCP gateway forwards host
loopback traffic to its API, with no outbound route from the emulator. The
Terraform provider routes S3, SQS, IAM and STS to that address,
uses dummy credentials and requires LocalStack's account ID. Artifact commands
run in the emulator's network with an explicit loopback endpoint. SQS URLs
returned by the emulator are intended for those container-side commands.

## Transfer and receive

Use the existing SQLite backup command to create a verified snapshot, then copy
the snapshot to the backup bucket. Keep the original backup independently. For
an existing host-side snapshot and report, run:

```bash
snapshot=/path/to/ideas-snapshot.sqlite3
backup_uri="s3://idea-finder-backups/${snapshot##*/}"
infra/localstack/aws.sh s3 cp - "$backup_uri" < "$snapshot"
(umask 077; infra/localstack/aws.sh s3 cp "$backup_uri" - > retrieved.sqlite3)
python -m idea_finder.backup verify retrieved.sqlite3
infra/localstack/aws.sh s3 cp - s3://idea-finder-reports/assessment.json < report.json

queue=$(infra/localstack/aws.sh sqs get-queue-url \
  --queue-name idea-finder-report-created --query QueueUrl --output text)
infra/localstack/aws.sh sqs receive-message --queue-url "$queue" --wait-time-seconds 10
```

To transfer a snapshot directly from the existing Compose backup volume, use
`docker compose --profile ops run --rm -T --entrypoint cat backup /backups/<snapshot>`
as the upload's input. Use the existing offline restore command with the verified
download when recovery is needed.

After handling a report event, acknowledge it with `sqs delete-message` and the
returned receipt handle. Consumers should allow for duplicate or reordered events
and ignore registration test events. Backup uploads do not enqueue report events.

## Monitoring and lifecycle

Start the existing Prometheus and Grafana services with the overlay when monitoring
is desired. The existing Grafana password-file setup applies.

```bash
docker compose -f compose.yaml -f compose.localstack.yaml \
  up -d localstack-gateway localstack-metrics prometheus grafana
```

Query `idea_localstack_service_ready` in Prometheus or the existing Grafana
Prometheus data source. Each S3, SQS, IAM and STS gauge reports health; Prometheus
`up{job="localstack"}` tracks exporter reachability. Docker also reports emulator
health and rotates LocalStack logs.

The emulator's resources and objects are ephemeral. After replacement, use a
fresh state directory or run Terraform apply to reconcile the previous state.
To destroy resources deliberately, remove the bucket objects first and run
`infra/terraform/tf.sh localstack destroy` while the emulator is running.

The IAM user and scoped inline policy exercise IAM configuration APIs. IAM
authorization enforcement, Cloud Pods and paid tooling are excluded. LocalStack
does not provide a durable disaster-recovery destination. Terraform configures
SSE-S3 and SQS-managed encryption settings. The Trivy customer-managed S3 key
check is waived for this emulator, and encryption at rest was not verified. Report storage has no
automatic retention policy.

Run the disposable drill with `timeout 300 infra/localstack/check.sh` from an
environment with the project installed. It uses synthetic data and a separate
Compose project and Terraform state. The drill checks apply, a no-change plan,
backup and report retrieval, S3-triggered SQS delivery, IAM policy retrieval,
Prometheus and destroy.

## Local verification

Terraform applied 11 resources and a second plan reported no changes. A SQLite
snapshot and a JSON report each survived an S3 upload and download byte-for-byte.
The downloaded snapshot passed SQLite integrity and schema verification. The
report upload generated an SQS ObjectCreated event with the expected bucket and
key, and the consumer acknowledged it. The IAM policy was retrieved and
Prometheus reported all four emulated services ready.

All eight targeted operations tests passed. The Terraform HIGH/CRITICAL scan
passed with the documented emulator-specific S3 key exception.
Terraform destroyed all 11 resources after removing the test objects.
