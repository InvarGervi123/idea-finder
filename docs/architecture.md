# Idea Finder architecture

Idea Finder collects public municipal records and official aggregates, classifies
individual records, and presents stored findings and evidence in a bilingual dashboard.
The default deployment is a single application instance backed by SQLite. PostgreSQL
and Kafka are opt-in paths for pooled access and asynchronous analysis.

## Runtime architecture

```mermaid
flowchart LR
    browser["Dashboard users"] --> app["Flask dashboard / Gunicorn"]
    browser -.-> gateway["Optional Kong / Istio entry"]
    operator["Operators / scheduled jobs"] --> cli["Python collection, ingestion and evaluation CLI"]
    gateway --> app
    app --> sqlite[("Default SQLite application state")]
    cli --> sqlite
    app -.-> pg[("Optional PostgreSQL application state and receipts")]
    cli -.-> pg
    cli --> registry[("SQLite model registry")]
    app --> registry
    cli --> inference["Ollama or optional OpenAI API"]
    cli -.-> kafka["Optional Kafka KRaft"]
    kafka --> worker["Analysis workers / optional KEDA scaling"]
    worker --> inference
    worker --> pg
    prom["Prometheus"] -->|scrapes| app
    prom -->|scrapes when enabled| worker
    grafana["Grafana"] --> prom
    app -.-> otel["OTLP Collector / Jaeger"]
    worker -.-> otel
    logs["Alloy"] --> loki["Loki"]
    grafana -.-> loki
```

## Data flow and ownership

```mermaid
flowchart TD
    json["Local Post JSON"] --> quality["Validate, redact and fingerprint batch"]
    quality --> archive["Restricted raw, processed and quarantine artifacts"]
    quality --> rows["Validated rows and quality report"]
    rows --> gate["Strict batch gate and managed Ollama ingestion"]
    public["Public municipal adapters"] --> direct["Direct CLI ingestion"]
    public --> producer["Optional redacting stream producer"]
    producer --> topic["Kafka raw-post topic"]
    topic --> consumer["Consumer validates and analyzes"]
    consumer -->|terminal record error| dlq["Dead-letter topic"]
    consumer -->|transaction| pg["PostgreSQL result and replay receipt"]
    pg -->|after DB commit| offset["Commit Kafka offset"]
    dlq -->|after publish| offset
    gate --> results["Application classifications"]
    direct --> results
    pg --> view["Dashboard and exports"]
    results --> view
    aggregates["Official aggregate collectors"] --> evidence["Application evidence records"]
    evidence --> view
    labels["Frozen evaluation fixtures / human review"] --> eval["Offline Ollama assessment"]
    eval --> registry["SQLite assessments and gated model promotion"]
    registry -->|active model, prompt and settings| gate
```

| Component | Responsibility and dependencies |
| --- | --- |
| Adapters and aggregate collectors | Normalize source records to the `Source` contract. Official aggregates write evidence without model inference. |
| Data-quality importer | Preserves exact input bytes and row quarantine references, archives processed artifacts, and commits redacted rows and the quality report together. Managed ingestion requires a nonempty batch with zero rejects. |
| Analyzer and model registry | The `Analyzer` contract returns Pydantic-validated decisions. Managed batch ingestion resolves an active Ollama release in a separate SQLite registry. Direct ingestion supports provider selection independently. |
| Application storage and dashboard | SQLite WAL supports local readers with a singleton deployment. PostgreSQL uses psycopg pooling. Flask reads results and evidence, suppresses private source links, and exposes health, readiness and metrics through the operational entry point. |
| Kafka producer and workers | Publish redacted events and store results and receipts atomically in PostgreSQL. Replay after an offset commit failure uses receipts. Model calls before a failed transaction and dead-letter publishes before a failed offset commit can repeat. |
| Recovery tooling | Verifies snapshots and recovery generations. Restore procedures cover application state and configuration, with separate handling for credentials, the model registry and Kafka replay history. |

## Technology inventory and engineering capabilities

The [package manifest](../pyproject.toml), [Dockerfile](../Dockerfile),
[Compose files](../compose.yaml), [Helm values](../infra/kubernetes/chart/values.yaml)
and [workflows](../.github/workflows/) hold dependency ranges, image digests and tool pins.

| Area | Technologies and capability | Operating references |
| --- | --- | --- |
| Application | Python 3.11+, setuptools and pip, Flask/Jinja HTML and CSS, Gunicorn, Pydantic, HTTPX, python-dotenv, tzdata, OpenAI SDK, SQLite, PostgreSQL and psycopg/psycopg-pool. The image uses Python 3.13 on Debian 13. | [App interfaces](../README.md#implementation), [PostgreSQL](../infra/postgresql/README.md) |
| Data Engineering | JSON archives and quality reports, SHA-256 artifact identity, redaction and quarantine, deterministic replay, SQLite and PostgreSQL storage, Kafka KRaft and confluent-kafka, transactional receipts and dead-letter handling. Terraform's LocalStack overlay exercises S3 artifacts, SQS events and IAM. | [Batch workflow](../README.md#validate-and-archive-source-data), [Quality report](../reports/data-quality.md), [Kafka](../infra/kafka/README.md), [LocalStack](../infra/localstack/README.md) |
| MLOps | Ollama structured inference, optional OpenAI direct inference, Qwen3 4B and Gemma 1B evaluations, frozen fixtures, resumable human review, SQLite release registry, metric thresholds, promotion and rollback. | [Runbook](../infra/mlops/README.md), [Evaluation evidence](../reports/mlops-pipeline.md) |
| DevOps | Docker, Compose, Buildx, Ansible and systemd for Linux operations. GitHub Actions runs pytest, Ruff, mypy and configuration gates. GitHub Releases, GHCR and Argo CD support release delivery and Git-based promotion and rollback. | [Host operations](../infra/OPERATIONS.md), [Release engineering](../infra/release/README.md), [GitOps delivery](../infra/kubernetes/argocd/delivery/README.md) |
| DevSecOps | Digest pins, Trivy secrets and vulnerability scans, CycloneDX SBOMs, Sigstore Cosign signing, Conftest/OPA Rego checks, Kyverno admission, scoped Kubernetes RBAC and NetworkPolicy, Vault KV v2 and file-backed credentials, Istio mTLS and Kong key authentication and rate limits. | [Security assessment](../reports/security-hardening.md), [Policy](../infra/policy/README.md), [Admission](../infra/kubernetes/admission/README.md), [Vault](../infra/vault/README.md) |
| SRE | Prometheus and its Python client, Grafana, OpenTelemetry SDK and OTLP/HTTP via Collector to Jaeger, Alloy to Loki, OpenCost request-based estimates, k6, LitmusChaos, backup and restore drills, health and readiness probes, proposed SLOs and fault procedures. | [Performance](../infra/performance/README.md), [Recovery](../infra/disaster-recovery/README.md), [Tracing](../infra/tracing/README.md), [Logging](../infra/logging/README.md), [OpenCost](../infra/kubernetes/cost-monitoring/README.md), [Chaos](../infra/kubernetes/chaos/README.md) |
| Platform Engineering | Repository platform CLI, Terraform, Kind/Kubernetes, kubectl, Helm, Kustomize, scoped Argo CD projects, KEDA Kafka lag scaling, Istio, Kong OSS and Argo Rollouts with Prometheus canary analysis. | [Platform CLI](../infra/platform/README.md), [Terraform](../infra/terraform/README.md), [Kubernetes](../infra/kubernetes/README.md), [KEDA](../infra/kubernetes/autoscaling/README.md), [Mesh](../infra/kubernetes/mesh/README.md), [Gateway](../infra/kubernetes/gateway/README.md), [Canary](../infra/kubernetes/progressive-delivery/README.md) |

## Deployment profiles and compatibility

| Profile | Dependencies and constraints |
| --- | --- |
| Native CLI | Python 3.11+ with SQLite by default. Demo runs can use bundled fixtures. Local or hosted inference requires the corresponding model endpoint and credentials. |
| Default Compose / Helm | App, SQLite, Ollama, Prometheus and Grafana. Helm uses persistent claims and singleton stateful workloads. Compose also supports Linux host automation through Ansible. |
| Minimal Compose / Helm | Reduce the local footprint through the [minimal profiles](../infra/resource-optimization/README.md). Check monitoring, inference and resource settings before enabling other overlays. |
| PostgreSQL / Kafka | PostgreSQL opens a separate application store. SQLite history requires a planned migration and the model registry remains SQLite. Kafka requires PostgreSQL and uses a private single plaintext KRaft broker. KEDA is Kubernetes-only and requires Kafka, with replica bounds capped by partition count. |
| Observability | Tracing and centralized logging have Compose and Kubernetes overlays. Compose logging needs v2.24.4+ for volume overrides and has backend-specific overlays. Bundled Loki and Jaeger storage is ephemeral. OpenCost requires Prometheus monitoring and mesh disabled. |
| Secrets / AWS emulation | Compose supports file-backed credentials and optional Vault overlays. Kubernetes Vault requires an HTTPS Vault endpoint and configured Kubernetes auth. LocalStack is Compose-only and needs its account token. |
| Kubernetes traffic and policies | The documented Kong profile uses Istio. Argo Rollouts requires Istio, monitoring, PostgreSQL and per-pod temporary app storage without an existing app claim. Install the controller and CRD prerequisites in the respective runbooks. Kyverno scopes admission to the workload namespace. Litmus requires the dedicated release and namespace, one app Deployment replica, a named pod and mesh disabled. |

## Verified results and production readiness

| Evidence | Observed scope and limits |
| --- | --- |
| [System integration](../reports/system-integration.md) | 35 tests, Ruff, mypy and the clean batch gate passed at the integration milestone. The report records Compose smoke and restore, Kind rollout and recovery, and successful hosted CI at `ddf4ad3`. The local vulnerability database download timed out. |
| [Final validation](../reports/final-validation.md) | Existing Kind verified Kong routing, authentication, throttling and status counters. PostgreSQL-backed canary promotion passed three Prometheus measurements and moved Istio weights from 80/20 to 100/0. Kyverno server dry-runs admitted the compliant pod and denied the insecure CronJob. Litmus recorded a pass and the replacement pod became Ready. OpenCost passed server dry-run only after an image pull timeout blocked runtime checks. |
| [Final k6 run](../reports/final-validation.md) | The local synthetic SQLite dashboard served 600 successful GET requests at 20 requests/s over 30 seconds, with 12.91 ms HTTP p95. |
| Other profile drills | [Recovery](../reports/disaster-recovery.md), [PostgreSQL](../reports/postgresql-infrastructure.md), [Kafka](../reports/kafka-event-streaming.md), [Tracing](../reports/distributed-tracing.md) and [GitOps](../reports/gitops-automation.md) record their tested environments. The [project ledger](../PROJECT_STATE.md) records feature-level results and gaps. |

Production readiness remains unverified. Local and earlier CI results establish
behavior only for the tested revisions and configurations. Outstanding work includes
production ingress and access controls, secrets and storage, recovery with independent
backups and cold pulls, representative load and SLO observation, broker security and
failover, and live Argo CD sync for the final opt-in profiles. OpenCost runtime
metrics and canary abort and rollback remain open. Both evaluated live models missed
the promotion floors on AI-generated labels. Human-reviewed evaluation and live
model promotion remain pending.

See the [architecture decisions](adr/) and [Hebrew guide](architecture.he.md).
