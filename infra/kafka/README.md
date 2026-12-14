# Kafka streaming

The optional streaming profile separates collection from AI analysis.

```mermaid
flowchart LR
  A[Public post adapter] --> B[Producer and versioned event]
  B --> C[Kafka posts topic]
  C --> D[Analysis consumer group]
  D --> E[PostgreSQL result and event receipt]
  D --> F[Kafka dead-letter topic]
  E --> G[Dashboard and export]
```

The producer uses the existing public-post adapters, redacts contact details in
post text, and sends version 1 events keyed by a hash of the post URL. Events
include the public source identifier and URL. Use sources approved for
retention in the broker. Official aggregate evidence and the managed,
quality-gated batch import keep their existing entry points. Direct analysis
and SQLite continue to work without Kafka.

Each consumer handles one record at a time. Consumers in the same group share
partitions. Configure the number of replicas and partitions together. Use the
same analyzer profile and credentials across the group. PostgreSQL stores one
receipt per analyzer and event ID in the transaction that stores or updates
the result. The event ID is derived from the redacted post. PostgreSQL locks
the source identity and URL separately so distinct records can proceed in
parallel while conflicting records serialize. The consumer synchronously
commits the next offset after the transaction succeeds. A crash before that
commit replays the message and the receipt suppresses repeat work. An external
AI request can run twice if the worker dies before its database transaction
commits. Changing the group can replay retained history. Keep receipts at
least as long as the history that operators can replay.

The worker retries model API and response-validation failures up to three
attempts by default. Invalid envelopes go directly to the dead-letter topic.
A dead-letter message contains the original topic, partition, offset, SHA-256
digest, reason, and attempt count. It omits original content and exception
text. The worker waits for broker acknowledgement of the dead-letter message
before committing the source offset. A crash in that gap can duplicate the
dead letter under the same deterministic locator key. Infrastructure errors
leave the source offset uncommitted. Resolve the dependency before restarting
a worker that consistently exits. To redrive, fetch the referenced original
record before its retention deadline, correct the cause, and republish with the
same event hash for unchanged content or a recalculated hash for corrected
content. Preserve normal authorization over payload access during redrive.

## Compose

Use the PostgreSQL password files described in the
[PostgreSQL guide](../postgresql/README.md). The following starts two workers
against a private, single-node Kafka KRaft broker.

```bash
export IDEA_KAFKA_PROVIDER=demo
compose=(docker compose -f compose.yaml -f compose.postgresql.yaml -f compose.kafka.yaml)
"${compose[@]}" build app
"${compose[@]}" up -d --scale kafka-worker=2 app kafka-worker
"${compose[@]}" run --rm kafka-producer produce --source sample
"${compose[@]}" exec app idea-finder export
```

For real analysis, select `ollama`, start the existing Ollama service, and
provision the model before publishing. For an OpenAI worker, mount a file and
set `OPENAI_API_KEY_FILE`. API usage is billed according to the configured
provider. For NYC311, run the producer with `--source nyc311` and optionally
mount the NYC token with `NYC_OPEN_DATA_APP_TOKEN_FILE`. Schedule the same
producer command using a host timer if deploying with Compose. Add the existing
monitoring profile to run Prometheus and Grafana. For tracing, include
`compose.tracing.yaml`, start its Collector and Jaeger, and set
`IDEA_KAFKA_OTLP_ENDPOINT=http://idea-otel-collector:4318/v1/traces`.

## Kubernetes and Argo CD

Provision the PostgreSQL and Grafana Secrets as described in the PostgreSQL
runbook. Apply a digest for the application image in shared environments.
Kafka uses the existing PostgreSQL service and creates a private broker
StatefulSet, a retained PVC, a topic administration Job, and a consumer
Deployment. The Kafka profile also enables a producer CronJob. Customize
`kafka.producer.source`, its schedule, and the optional Secret before enabling
production collection. Public provider egress uses the chart's explicit
`kafka.producerHTTPSPeers` and `kafka.workerHTTPSPeers` allowlists. The optional
worker Secret uses key `openai_api_key`. The optional producer Secret uses
`nyc_open_data_token`.

```bash
helm upgrade --install idea infra/kubernetes/chart -n idea-finder \
  -f infra/kubernetes/profiles/kafka.yaml --set-string app.image="$APP_IMAGE" \
  --wait --timeout 5m

kubectl kustomize infra/kubernetes/kafka --enable-helm \
  --load-restrictor LoadRestrictionsNone > kafka-manifests.yaml
# The Kafka overlay shares the parent Helm chart. Render from a trusted checkout.
# Set the application image digest before applying the rendered manifests.
kubectl -n idea-finder apply -f kafka-manifests.yaml
```

Use the existing scoped AppProject and Application for Argo CD. Set the
application image, select the Git revision, and sync. PostSync verifies
worker readiness and its metrics endpoint. To run collection immediately,
create a Job from the producer CronJob using
`kubectl -n idea-finder create job --from=cronjob/idea-kafka-producer NAME`.

For lag-based worker scaling with KEDA, use the [autoscaling profile](../kubernetes/autoscaling/README.md).

## Configuration and monitoring

Set `IDEA_KAFKA_TOPIC`, `IDEA_KAFKA_DLQ`, `IDEA_KAFKA_GROUP`,
`IDEA_KAFKA_PARTITIONS`, and `IDEA_KAFKA_ATTEMPTS` in Compose or the
corresponding Helm values. The input and dead-letter topics retain seven and
fourteen days respectively, with an additional 256 MiB per-partition cap
for each topic. Size broker storage for partitions, segment overhead and
consumer offsets. The topic admin command verifies the existing partition and
replica counts. Apply a planned topic migration before changing them, since
adding partitions can change key placement. The KRaft cluster ID is configurable
and should remain stable for the lifetime of its data volume.

The worker exposes liveness, broker readiness, outcome counters and processing
duration. Prometheus discovers each worker, and Grafana includes availability
and outcome panels. Use Kafka's consumer group tooling to inspect per-partition
lag and offsets. Producer and consumer spans propagate W3C trace context
through Kafka headers. Log messages, trace attributes and metric labels omit
post content. The Kafka client accepts a file-backed JSON security configuration
through `IDEA_KAFKA_CLIENT_CONFIG_FILE` for separately operated TLS/SASL brokers.
The bundled broker stays on an isolated private network with plaintext
transport and no host port. Use an authenticated multi-broker installation
for cross-boundary traffic and broker failover. PostgreSQL archives include
event receipts. Kafka volume recovery and broker replay history are separate
from PostgreSQL backups. Pause consumers during a database restore and reset
their offsets to cover the gap between the restored data and the previous
consumer position. A fresh consumer group replays all retained input. Check
retention before relying on that recovery path. Migrations are forward-only.
An application image that predates schema version 2 cannot open the migrated
database.

## Reproduce

```bash
python -m pip install -e '.[dev]'
pytest -q
ruff check .
ruff format --check .
mypy
docker build -t idea-finder:local .
timeout 260 infra/kafka/check-compose.sh
timeout 180 infra/postgresql/check-compose.sh
# With the app image loaded into local Kind and Argo CD already installed:
IDEA_KAFKA_CHECK=true timeout 500 infra/postgresql/check-kubernetes.sh kind-idea-ci
```
