# Distributed tracing

Idea Finder exports spans by OTLP/HTTP to the OpenTelemetry Collector, which
batches and forwards them to Jaeger. The app traces dashboard requests,
collection and source HTTP attempts, ingestion and classification, Ollama and
OpenAI inference, and SQLite work inside sampled operations. Prometheus and
Grafana use their existing configuration. Health, readiness, metrics and static
requests do not create request traces.

## Settings and access

Tracing is opt-in. For a standalone CLI or Gunicorn process, set
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to the full OTLP/HTTP URL including
`/v1/traces`. The Compose overlay and Helm chart supply the URL when enabled.
`IDEA_FINDER_TRACE_SAMPLE_RATIO` controls the fraction of root traces sampled,
defaults to `0.05` and accepts values from 0 to 1. Children inherit their parent's
sampling decision, so an unsampled trace cannot be recovered after an error.

Set `IDEA_FINDER_TRUST_TRACEPARENT=1` only behind an ingress that overwrites or
strips untrusted trace headers. A trusted upstream controls the trace ID and
sampling flag. The default starts a fresh trace. The configured Ollama
endpoint receives only the W3C `traceparent` header and should be under your
control. Public data sources and OpenAI receive no trace context from Idea
Finder. Spans use fixed operation names, route templates, status codes and a
database system label. Queries, source records, SQL, paths, model names,
prompts, tokens, baggage, tracestate, and exception messages or stack traces
are excluded.

The Python SDK buffers up to 512 spans per process in batches of up to 64 with a
two-second export timeout. The Collector limits incoming payloads to 1 MiB,
uses a memory limiter, and caps its exporter queue and retry interval. Jaeger
keeps up to 1,000 traces in memory and loses them on restart. Both containers
have CPU and memory limits. A sustained outage can drop traces while the app
continues to serve and write SQLite data. The bundled ephemeral backend suits
local or short-term diagnosis. Use a durable backend, authentication and
encrypted transport for shared deployments that need retention or cross-network
traffic. The bundled endpoints assume a trusted local network.

## Docker Compose

```sh
docker compose --env-file .env.example -f compose.yaml -f compose.tracing.yaml \
  up --build -d app idea-otel-collector idea-jaeger
```

Jaeger listens at `http://127.0.0.1:16686` by default. Select the `idea-finder`
service and generate dashboard requests or run an ingest. Configure the host
port with `JAEGER_PORT`. Use the existing `monitoring` profile with your
Grafana password file to run both observability stacks together.

## Helm, Kustomize and Argo CD

Enable `tracing.enabled=true` on the existing Helm chart, with optional
`tracing.sampleRatio` and `tracing.trustTraceparent` values. Use one tracing
stack per namespace. The Collector and Jaeger each have a ClusterIP service
and restricted NetworkPolicies. Use `kubectl -n NAMESPACE port-forward
service/idea-jaeger 16686:16686` to query the local instance.

To manage the same tracing workloads separately, leave Helm's
`tracing.enabled` false, enable the app settings through your deployment
configuration, and apply the standalone Kustomize base in the app namespace.

```sh
kubectl -n NAMESPACE apply -k infra/kubernetes/chart/files/tracing
```

Point the app to `http://idea-otel-collector:4318/v1/traces`. The base expects
the chart's app pod labels. The Helm and Kustomize deployment paths each roll
the tracing pods when their configuration changes. The Argo CD example tracks
this feature branch and needs an app image containing this code. The existing
local delivery profile enables tracing at a 100% sample rate and trusts the
smoke driver's parent headers. Its CI drill runs the Jaeger checks after
staging PostSync succeeds.

## Reproduce checks

```sh
pytest -q
ruff check .
ruff format --check .
mypy
infra/validate.sh
docker compose --env-file .env.example build app
infra/tracing/smoke.sh
infra/tracing/smoke.sh kind-NAME NAMESPACE_AND_HELM_RELEASE
```

The Compose smoke uses an isolated project and removes its resources. It
queries exact trace IDs through `GET /api/v3/traces/{id}` and checks parent
IDs, errors and a privacy marker. The collection and Ollama-compatible HTTP
responses come from a local fixture. The outage drill stops the Collector,
checks the dashboard, ingest, SQLite results and Prometheus metrics, then
restarts it and verifies a new trace. The Kind check expects tracing enabled
with a sample ratio of 1 and trusted parent headers.

- [OpenTelemetry Python exporters](https://opentelemetry.io/docs/languages/python/exporters/)
- [Jaeger v3 querying API](https://www.jaegertracing.io/docs/2.23/architecture/apis/)
- [Jaeger memory storage](https://www.jaegertracing.io/docs/2.14/storage/memory/)
