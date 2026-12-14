# Centralized logging

Loki and Alloy are opt-in local services. Grafana provisions the **Idea Finder Logs**
dashboard next to the existing metrics dashboard. Application request records
include status, duration, a fixed route, and the OpenTelemetry trace ID when a
sampled span is active. Open a log's details and choose **View trace** to query
Jaeger. The trace can expire independently of the log.

In Grafana Explore, select Loki and use a LogQL query such as

```logql
{service_name="app"} | json | trace_id="0123456789abcdef0123456789abcdef"
```

## Docker Compose

Provide the existing Grafana password file and build the application image from
this revision. Start the collectors first to capture initial service logs.

```bash
docker compose --env-file .env.example build app
compose=(docker compose --env-file .env.example -f compose.yaml -f compose.tracing.yaml -f compose.logging.yaml --profile monitoring)
"${compose[@]}" up -d --wait idea-alloy idea-loki
"${compose[@]}" up -d
```

Docker sends RFC5424 UDP syslog to host loopback on port 1514. Set
`IDEA_SYSLOG_PORT` when another stack uses it. Use a local Docker daemon and
Docker Compose v2.24.4 or newer for the volume override tag. For PostgreSQL and
Kafka, include their existing service overlays and append
`compose.logging-postgresql.yaml` and `compose.logging-kafka.yaml` for the
corresponding services. Docker's bounded local log cache still supports
`docker compose logs`.

## Kubernetes and Argo CD

Enable the Helm profile in `infra/kubernetes/logging/values.yaml`, or use
`kubectl kustomize --enable-helm infra/kubernetes/logging`. For Argo CD, use
`infra/kubernetes/argocd/application-logging.yaml` with the scoped AppProject
and set the application image digest before syncing. The example selects the
logging and tracing profile. Existing installations can enable both values in
their current release, including when they already use PostgreSQL, Kafka or Vault.

Set `logging.apiServerCidrs` to the Kubernetes API service and backend IPs
that your CNI evaluates for egress. The included private ranges are for
local clusters. Alloy reads logs through namespace-scoped `pods/log` RBAC
using a projected service account token. Put the release in its own namespace
because Kubernetes grants this permission for every pod in that namespace.
Alloy discovers the release's allowed components and the chart's tracing
services. Loki has no ingress or host port. The NetworkPolicies require a CNI
that enforces them and allow Grafana and Alloy to reach Loki.

## Storage, privacy and failure behavior

Loki uses local TSDB storage with 24-hour retention and a two-hour asynchronous
delete delay. Grafana queries look back up to 24 hours. Both platforms cap the
RAM-backed Loki filesystem at 256 MiB and cap Alloy working storage at 16 MiB.
Logs can be lost sooner if that cap is reached, and Loki data is lost when
its Compose container stops or its Kubernetes pod is replaced. Kubernetes may
preserve the volume during a same-pod container restart. Sized storage and short
retention suit local development and diagnostics.

Only the fixed `service_name` is indexed. Alloy reconstructs each stored line
before it reaches Loki. It accepts a fixed set of application event names,
methods, routes and numeric fields, and keeps trace IDs in the JSON body.
Infrastructure log lines become event and recognized severity summaries. Raw
payloads, exception messages, arbitrary key-value pairs, URLs and headers stay
outside Loki. The original stdout streams and Docker's local cache or
Kubernetes container logs remain subject to the workloads' native controls.

The collector uses bounded retries and sends without a disk queue. An unavailable
collector, unavailable Loki or full storage can drop logs without blocking the
application. Use the Alloy readiness endpoint and its `loki_write_*` metrics to
diagnose delivery failures. The Compose Alloy probe checks both endpoints.

Run `infra/logging/smoke.sh` against the locally built application image.
The disposable Compose project verifies log queries, Grafana provisioning,
Jaeger correlation, privacy filtering and recovery after stopping both logging
services. Logs are discarded when the project is removed.
