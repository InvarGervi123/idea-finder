# Project state

## Architecture documentation

- `feature/architecture-documentation` extends `feature/final-validation` at `fc705d7`.
- The [architecture guide](docs/architecture.md) consolidates runtime and data-flow
  diagrams, the technology inventory, profile constraints, and evidence links.
  The [final validation report](reports/final-validation.md) remains the source
  for the local probes. Production readiness remains open, including OpenCost
  runtime metrics, canary abort and rollback, and model validation on reviewed data.
- This documentation milestone checks links and project scope without rerunning
  infrastructure tests.

## Model evaluation

- `feature/model-evaluation` extends `feature/next-stage` at `4caefeb`.
  Evaluation runs separately from production and reuses the Ollama request and response path.
- The frozen pilot and held-out fixtures contain 24 municipal records each.
  Reference labels are AI-generated. Human-validated labels can be scored as a separate group.
- The evaluator scores predictions deterministically, caches valid responses, and writes JSON
  and Markdown reports with live latency, throughput and sampled model allocation.
- Verified with 16 automated tests, Ruff, mypy and Git whitespace checks. For future prompt
  development, use the pilot split and reserve held-out for evaluation after settings are fixed.

## DevOps infrastructure

- `feature/devops-infrastructure` builds on `feature/model-evaluation` at `6f2cecf`.
- Added the opt-in Gunicorn entry point with SQLite readiness, structured request
  logging and Prometheus metrics. Existing CLI and dashboard behavior is preserved.
- Added online SQLite snapshots, restore verification, retention and atomic offline
  recovery with preservation of the previous database.
- Runtime verification passed with 21 tests, Ruff and mypy.
- Added digest-pinned container defaults, Compose with Ollama and monitoring, CI with a Trivy
  gate, and Ansible deployment with Vault-backed credentials and a daily systemd backup timer.
- Local verification passed for the Gunicorn HTTP smoke test, JSON log privacy, SQLite restore
  and export comparison, Compose configuration, official image manifests, Grafana JSON,
  Ansible syntax, rendered systemd units, workflow syntax and Git whitespace checks. A clean
  production package install passed `pip check` and the HTTP smoke test. A disposable Docker
  project verified Compose's ephemeral loopback networking.
- Verified the cached Python image against its pinned digest and built the app image locally.
  The disposable app and backup services passed readiness, metrics, structured logs, online
  backup, and offline restore with identical exports.
- Applied Debian security updates, removed pip from the runtime image, and moved to a
  verified, digest-pinned Debian 13 Python base. The final image has zero Trivy critical
  findings and zero fixable HIGH or CRITICAL findings. The broader scan reports 11 distinct
  HIGH advisories across Debian packages with no reported fix.
- `infra/smoke.sh` passed locally with the exact default Compose stack, including digest-pinned
  Ollama 0.40.21, Prometheus, and Grafana. It verified the app-to-Ollama API, Grafana provisioning
  and file-backed login, a live Prometheus scrape through Grafana, and identical SQLite exports
  after backup and recovery.
- GitHub Actions and deployment to a Linux target have not been exercised.

## Performance and reliability

- `feature/performance-reliability` extends the DevOps branch at `6573821`.
- Dashboard admission, socket limits, SQLite timeout and Ollama queue bounds limit
  overload. A separate ingestion lock preserves deduplication while releasing the live
  database writer during inference.
- See [performance operations](infra/performance/README.md) for workload commands,
  proposed objectives and runbooks, and [local measurements](reports/performance-reliability.md)
  for results and limitations.
- Verified 26 tests, Ruff, mypy, HTTP load and CI budget runs, the image build,
  infrastructure validation, the pinned monitoring and restore smoke test, and all
  five disposable Compose fault scenarios. CPU-only Ollama results are local.
- Next production validation needs representative traffic, the deployment model
  and hardware, ingress telemetry, and observation of the proposed SLOs.

## Security hardening

- `feature/security-hardening` extends `feature/performance-reliability` at `16edfb6`.
- Browser defenses cover escaped text, legacy outbound links, and restrictive headers.
  CI checks committed secrets, container isolation, OS and Python advisories, and
  CycloneDX inventory. See the [security assessment](reports/security-hardening.md).
- On isolated Ollama 0.40.19, installed Qwen returned valid structure in all three
  probes and misclassified the pilot exclusion. Gemma's reproduced token-repeat
  HTTP 500 cleared for the same input when the schema was sent to the server.
- Verified 30 tests, Ruff, mypy, the HTTP gate, the final image and pinned Compose
  smoke test, all five fault drills, zero secret scanner findings, and a 116-component
  CycloneDX inventory. The local advisory database download timed out through the
  primary and mirror registries. Verify the vulnerability verdict in CI.

## Kubernetes and GitOps

- `feature/kubernetes-gitops` extends `feature/security-hardening` at `de5fb91`.
- Added a Helm chart and scoped Argo CD templates. Stateful workloads use singleton
  Recreate updates. Compose is unchanged.
- The existing Kind cluster passed full-stack and app-only rollout, missing-image
  failure, rollback, and pod replacement drills. SQLite export and claim identity
  survived rollback. Monitoring, security boundaries, and Ollama reachability passed.
- See the [deployment guide](infra/kubernetes/README.md) and
  [verification report](reports/kubernetes-gitops.md). Live Argo reconciliation,
  GitHub Actions, and production storage, ingress, and inference remain unverified.

## Disaster recovery

- `feature/disaster-recovery` extends `feature/kubernetes-gitops` at `0aa8a16`.
- Added automated external SQLite and deployment configuration backups, SHA-256 and
  SQLite verification, and fresh-target restores for Compose and Helm. The archive
  selects the newest valid generation and falls back when newer generations are missing
  or corrupted. Credentials come from separately managed files.
- The [runbook](infra/disaster-recovery/README.md) covers Terraform reconstruction of a
  disposable Kind cluster, Ansible preparation of a replacement Compose host, backup
  scheduling and recovery checks.
- See the [drill report](reports/disaster-recovery.md) for timings and evidence. Production
  storage, provisioning, secret-manager access and cold image/model pulls remain unverified.
- Verified both disposable drills and 31 tests. Compose recovered in 20.992 s from a
  3.489 s-old point. Kind recovered in 75.270 s from a 3.529 s-old point.

## Resource optimization

- `feature/resource-optimization` extends `feature/disaster-recovery` at `7447024`.
- Flattened the patched app filesystem and avoided importing the inference SDK from the
  dashboard process. Image size fell from 251.0 to 224.8 MB.
- Added [minimal Compose and Helm profiles](infra/resource-optimization/README.md) and
  configurable Ollama idle residency. With the tested Qwen3 4B model, 15 seconds of
  residency preserved relevance and category decisions on all 24 held-out records.
- Verified 31 tests, both disaster recovery paths, full Compose smoke and fault drills,
  restricted Helm rollout and rollback, and an optimized image SBOM and secret scan.
  The remote Trivy vulnerability advisory database timed out at both registries.
- See the [report](reports/resource-optimization.md) for measured CPU, memory, disk,
  startup and latency, resource-cap boundaries and cost scenarios.

## MLOps pipeline

- `feature/mlops-pipeline` extends `feature/resource-optimization` at `3c17c3b`.
- Managed Ollama ingestion uses a SQLite registry with frozen assessment artifacts,
  transactional promotion and rollback, and bounded telemetry. Unmanaged ingestion
  remains available through the existing CLI.
- Verified the release lifecycle and metrics with deterministic fixtures and 32 tests.
  The local Gemma assessment completed all 24 held-out records and failed promotion
  on all three quality thresholds.
- Added model panels to the existing Compose and Helm Grafana dashboard and
  included deterministic release checks in the CI test suite. Ruff, mypy,
  infrastructure validation, dashboard parity, and the HTTP gate passed locally.
- See the [operations guide](infra/mlops/README.md) and
  [local benchmark](reports/mlops-pipeline.md). Promotion of a real candidate and
  validation on human-reviewed production data remain open.
- Compared installed Qwen 4B and Gemma 1B on identical held-out inputs and request
  settings. Qwen reached 70.83% accuracy, 66.67% F1 and 75.00% end-to-end category
  accuracy. Both failed promotion floors on the AI reference labels.
- Added a resumable interactive reviewer for the 24 held-out labels. Verified
  with 33 tests, Ruff and mypy. Human decisions are pending, so both fresh
  evaluations on reviewed labels and any promotion remain pending.

## Data engineering

- `feature/data-engineering` extends `feature/mlops-pipeline` at `f7e9e17`.
- The bounded JSON batch importer keeps byte-for-byte inputs and row quarantine
  references locally, writes redacted records to the app SQLite database, and
  tracks deterministic artifact hashes. The existing MLOps fixture is unchanged.
- Targeted import, replay, quarantine, privacy, metrics and gate checks passed.
  The full suite passed with 34 tests, Ruff and mypy.
- Added deterministic CI gating and Prometheus/Grafana quality metrics. The
  sample passed 4/4, a mixed batch accepted 5/14 and quarantined 9/14, and an
  invalid UTF-8 batch was archived and rejected. SQLite integrity and live
  metrics checks passed. See the [data quality report](reports/data-quality.md).
- The import currently accepts local JSON Post snapshots. Human review and
  model evaluations on reviewed labels remain pending.

## System integration

- `feature/system-integration` extends `feature/data-engineering` at `8b0a78b`.
- Closed the local quality-to-inference handoff with gated managed batch ingestion,
  redacted inputs and non-linkable source identifiers. Both gates remain enforced.
- Verified 35 tests including synthetic promotion, rejection, inference failure,
  privacy, retry, SQLite and dashboard behavior. Expanded existing Compose and
  Kind smoke scripts to check quality metrics and state survival.
- Verified both Compose and Kind stacks, followed by five Compose fault drills.
  Kind rollback took 7 s and retained the claim, classifications and quality rows.
- Fresh-target recovery measured 18.685 s in Compose and 75.059 s in Kind.
  Secret scanning and a 116-component SBOM passed. Both vulnerability advisory
  downloads timed out locally. Real managed inference remains unverified.
- See the [architecture and ADRs](docs/architecture.md), [Hebrew guide](docs/architecture.he.md)
  and [verification report](reports/system-integration.md). No model was promoted
  outside isolated synthetic tests. Human review remains pending.
- GitHub Actions run 49094567976 passed Python 3.11 and 3.13 and infrastructure
  checks at `ddf4ad3`, including the hosted image vulnerability gate.

## GitOps automation

- `feature/gitops-automation` extends `feature/system-integration` at `d9c841b`.
- Added restricted Argo CD staging and production-like applications using the
  same chart. Full PostSync results for an exact staging revision gate the Git
  production ref. Local Git hooks guard the ref and publish changes automatically.
- Promotion policy and rendered-hook checks passed. The native Git fixture and
  PostSync reconciled both environments in the existing Kind cluster.
- In Kind, automatic staging and production PostSync passed. Drift repaired in
  5 s. A failed staging hook blocked both the promotion command and direct
  production push. Git rollback through both environments took 35 s. Both
  SQLite exports and claim identities were verified after recovery. The
  subsequent Git-managed app image-reference update took 18 s per environment.
- See the [GitOps runbook](infra/kubernetes/argocd/delivery/README.md) and
  [measured reconciliation report](reports/gitops-automation.md). The two local
  environments were retained on kind-chaoslab. Human model-label review is pending.

## Distributed tracing

- `feature/distributed-tracing` extends `feature/gitops-automation` at `61fb6c4`.
- Added sampled OTLP/HTTP tracing of real application boundaries with bounded
  buffers, a private Collector/Jaeger path, and opt-in trusted W3C context.
- Verified 40 tests, static checks, a local Compose Collector outage and
  recovery, restricted Kind Helm and Kustomize deployments, and a healthy Argo CD
  sync from GitHub. The [verification report](reports/distributed-tracing.md)
  records trace IDs and assertions.
- The [tracing runbook](infra/tracing/README.md) covers Compose, Helm, Kustomize,
  Argo CD integration, and ephemeral Jaeger storage.

## PostgreSQL infrastructure

- `feature/postgresql-infrastructure` extends the tracing branch at `a492208`.
  SQLite stays the default. PostgreSQL adds a per-process pool, versioned schema
  migrations, private deployment profiles and logical archive recovery.
- Verified 40 existing tests, the real PostgreSQL Compose test and recovery drill,
  static checks, a restricted Kind deployment, and Argo CD PostSync from a local
  Git fixture. The Kubernetes backup Job and PostgreSQL pod replacement preserved
  the claim and exported data.
- See the [operations guide](infra/postgresql/README.md) and
  [results](reports/postgresql-infrastructure.md). Deployment-specific TLS,
  off-host archive storage and production recovery objectives remain open.

## Kafka event streaming

- `feature/kafka-event-streaming` extends PostgreSQL infrastructure at
  `363f18f`. It adds opt-in Apache Kafka KRaft, independent collection and
  consumer groups, and a PostgreSQL receipt migration for idempotent replay.
- Local real-broker drills exercised parallel partition consumption, replay,
  the database-commit/offset-commit crash window, dead letters, trace
  propagation, and broker replacement. PostgreSQL and Kind/Argo checks
  exercised persistent claims and recovery.
- See the [operations guide](infra/kafka/README.md) and
  [verification report](reports/kafka-event-streaming.md). The bundled
  single-node broker uses private plaintext transport. Multi-broker failover,
  encrypted production transport and real provider workloads remain open.

## Terraform infrastructure

- `feature/terraform-infrastructure` extends the Kafka branch at `8aa3a9b`.
  Three reusable modules provision namespaces and policy, install Argo CD,
  and register scoped GitOps applications. Platform, development, and staging
  have separate local state bound to the target cluster UID.
- Local Kind verification covered real apply and destroy, no-change plans,
  development drift repair without staging changes, and recreation with
  fresh namespace identities and a successful Argo CD PostSync.
- The [bootstrap guide](infra/terraform/README.md) and
  [verification report](reports/terraform-infrastructure.md) record
  commands, Trivy and regression results, and production limitations.

## Local AWS infrastructure

- `feature/aws-localstack` extends `feature/terraform-infrastructure` at `a9ab772`.
  An opt-in Compose overlay runs a pinned Apache-2.0 LocalStack Community archive
  without a subscription or auth token. The Terraform runner uses independent
  local state and loopback AWS API endpoints. The emulator runs on an internal
  Docker network.
- Terraform manages S3 backup and report buckets, S3 report notifications to
  SQS, and a scoped IAM policy. Prometheus scrapes the emulator's service health.
  The [LocalStack guide](infra/localstack/README.md) covers transfer, delivery,
  monitoring and teardown.
- The archived image is unsupported and emulator state is ephemeral. IAM
  enforcement and Cloud Pods are excluded. Full regression runs in GitHub Actions.
- Verified all 11 resources applied and destroyed with a no-change plan in
  between. Backup and report copies matched byte-for-byte, SQLite verification
  passed, SQS delivered the report event, the IAM policy was readable, and all
  four Prometheus service health gauges were ready. Eight targeted operations
  tests and the Terraform HIGH/CRITICAL scan passed.

## Internal developer platform

- `feature/platform-engineering` extends `feature/aws-localstack` at `6cb6651`.
  The [platform guide](infra/platform/README.md) covers the unified CLI,
  minimal Compose development, and Terraform/Argo CD staging on local Kind.
- The CLI checks target identity, requires interactive Terraform approval,
  submits Argo sync without pruning, and delegates SQLite backup and
  confirmed fresh-target recovery to the existing recovery automation.
- Verified 10 targeted CLI tests, Ruff and the development doctor against
  the local Docker daemon. Live platform deploy and recovery were not run
  locally. Full regressions are delegated to the existing GitHub Actions workflow.

## Release engineering

- `feature/release-engineering` extends `feature/platform-engineering` at
  `80980db`. The [release runbook](infra/release/README.md) covers SemVer,
  automated notes and changelog, packaging, signing, and Argo CD delivery.
- The local unsigned `0.1.0` dry run built the wheel, sdist and amd64 container
  from the platform source snapshot. Package and runtime versions, container
  HTTP health, the 133-component Trivy SBOM, provenance and eight SHA-256
  entries passed validation.
- Eight targeted cases passed for version planning, exact tag validation,
  tampering, staging signature rejection and rollback in an isolated Git
  fixture. Ruff, Bash syntax, actionlint and Helm chart lint passed.
- Full regression is delegated to GitHub Actions. Publication and real keyless
  signing were outside the dry run. No release, Git tag, registry upload or
  live Argo deployment was used in verification.

## Policy as Code

- `feature/policy-as-code` extends `feature/release-engineering` at `42db108`.
  CI gates rendered Kubernetes and Helm manifests and tracked Terraform source
  with reusable Rego policies and checksum-pinned Conftest 0.62.0 (OPA 1.6.0).
- Eight Rego tests, 1,056 Kubernetes checks and 40 Terraform checks passed locally.
  The negative fixtures produced 22 Kubernetes and seven Terraform denials
  covering every expected rule ID. Bash syntax, actionlint and Git whitespace
  checks passed. The policy gate did not use a cluster or apply infrastructure.
- The [policy guide](infra/policy/README.md) covers the exact-scope, expiring
  exception format and static analysis limits. Full regression runs in hosted CI.
- The initial hosted run could not load the exception data because the
  repository-wide `data/` ignore rule excluded it. The exception registry
  is now tracked through a file-specific override.

## Secrets management

- `feature/secrets-management` extends `feature/policy-as-code` at `e99105c`.
  Vault KV v2 is opt-in for provider credentials and the PostgreSQL app
  password. Compose uses scoped renewable file tokens. Kubernetes uses
  separate workload identities, projected JWTs and short-lived batch tokens.
- Real TLS Vault 1.21.4 checks passed for authorized and denied KV operations,
  versioned CAS rotation, token renewal and replacement, certificate rejection,
  a sealed-server failure and log redaction. Existing Kind TokenReview accepted
  the scoped service account and audience and rejected mismatches. A disposable
  PostgreSQL 17.9 instance accepted fresh Vault-backed pools before and after
  rotation and rejected the former password.
- Compose renders, Helm lint, Kustomize, Conftest, Ruff, mypy and actionlint
  passed. Full regression runs in GitHub Actions.
- See the [Vault runbook](infra/vault/README.md) for provisioning, unseal,
  rotation and recovery. Production Raft recovery and live Argo CD sync
  remain untested. PostgreSQL bootstrap and archives use operator-managed files.

## Centralized logging

- `feature/centralized-logging` extends `feature/secrets-management` at `ee2eae0`.
  The opt-in Loki and Alloy stack provides a Grafana logs dashboard with
  Jaeger links for sampled requests. Alloy reconstructs entries from approved
  fields and indexes only service names.
- Loki has 24-hour retention and a 256 MiB volatile storage cap. The
  [logging runbook](infra/logging/README.md) covers deployment, source scope,
  query examples and log delivery during outages.
- Live Compose checks passed for Docker application logs, infrastructure
  syslog, Grafana Loki queries, Jaeger trace correlation, payload rejection and
  recovery after stopping both logging services. The run mounted the current
  source into a cached application image.
- Helm lint, Kustomize, existing Kind server dry-run, Compose configuration,
  Alloy configuration validation, Conftest, 12 targeted Python tests, Ruff,
  mypy and actionlint passed. Full regression runs in GitHub Actions.
- Live Argo CD sync, Kubernetes log collection, retention expiry and storage
  saturation remain unverified.

## Event-driven autoscaling

- `feature/event-driven-autoscaling` extends centralized logging at `9b61075`.
  The opt-in KEDA profile scales the PostgreSQL-backed Kafka workers from zero
  to three by default. Helm and Kustomize render the ScaledObject, and Argo CD
  permits it through the scoped AppProject. The worker's existing offset and
  receipt logic is unchanged.
- The [autoscaling runbook](infra/kubernetes/autoscaling/README.md) covers
  pinned KEDA installation, replica bounds, cooldown, monitoring, migration
  and the single-broker plaintext deployment limitations.
- Helm lint, Kustomize, Conftest, four invalid-setting cases, restricted Kind
  server dry-run, Argo CD manifest server dry-run and the targeted GitOps
  promotion test passed. Real Prometheus and Grafana checks and the isolated
  PostSync job passed. Full regression runs in GitHub Actions.
- Existing Kind with real KEDA 2.18.3, Kafka 4.1.2 and PostgreSQL 17.9 reached
  three ready workers while processing 180 records and returned to zero.
  Using a delayed demo analyzer and shortened test intervals, the first
  drain committed offset 60 on each partition. Replaying all records woke
  the workers and committed offset 120 on each partition before scaling
  back to zero. PostgreSQL retained exactly 180 receipts and 180 results.
- Live Argo CD reconciliation and production inference are outside the local
  drill.

## Istio service mesh

- `feature/service-mesh` extends the event-driven autoscaling branch at
  `71d77f9`. The opt-in Helm, Kustomize and Argo CD profile adds dedicated
  workload identities, strict mTLS, scoped authorization and bounded HTTP
  routes with retries disabled. The [runbook](infra/kubernetes/mesh/README.md)
  covers the pinned platform install, deployment, troubleshooting and rollback.
- Istio 1.32.1 on existing Kind verified authorized HTTP access, Envoy 403
  for unauthorized identity and operations, a plaintext reset, active
  certificates and loaded routes. Prometheus scraped the app, Istio proxy
  and Kafka worker. Grafana queried Prometheus, Jaeger received proxy spans,
  and the isolated PostSync job passed.
- Kafka sample replay woke a meshed worker from zero and KEDA returned it to
  zero. PostgreSQL retained four receipts and four results. Helm lint,
  Kustomize render, Argo server dry-run, 11 Rego unit checks, 2,268 Kubernetes
  policy checks, 40 Terraform checks and eight targeted Python tests passed.
- Live Vault integration, Argo reconciliation, rollback and production
  inference were outside the drill. One Vault integration test was skipped.
  Full regressions run in GitHub Actions. The isolated Kind release and
  Istio control plane remain available for inspection.

## Kong API gateway

- `feature/api-gateway` extends `feature/service-mesh` at `74840d0`.
  The opt-in [gateway profile](infra/kubernetes/gateway/README.md) adds
  digest-pinned Kong OSS in DB-less mode, Secret-backed header authentication
  and a per-consumer local rate limit. It reuses Istio, NetworkPolicy and Prometheus.
- Default Helm output matches the base. Helm lint, Kustomize rendering and
  276 policy checks passed. The restricted Kind smoke test timed out before
  the Kong container started, so live routing, authentication, rate limiting
  and monitoring remain unverified. Full regression runs in GitHub Actions.

## Progressive delivery

- `feature/progressive-delivery` extends `feature/api-gateway` at `b65cefb`.
  The opt-in [profile](infra/kubernetes/progressive-delivery/README.md) pins
  Argo Rollouts v1.11.0 and uses a 20% Istio canary with Prometheus analysis,
  automatic abort and a PostgreSQL-backed stable revision.
- Helm lint, default render parity, Kustomize, 200 policy checks and Kind
  server dry-runs for the profile and Argo CD Application passed. The restricted
  Kind smoke test started the controller and healthy stable revision. The
  canary pod could not schedule because the existing node had insufficient
  CPU, so promotion, analysis failure and rollback remain unverified.
  The smoke namespace was removed and the pinned CRDs remain installed.

## Admission policies

- `feature/admission-policies` extends `feature/progressive-delivery` at
  `0e2d171`. The opt-in Kyverno chart scopes workload security and resource
  enforcement to the workload namespace. Helm, Kustomize and a separate Argo
  CD Application share the same policy. The existing Conftest gate continues
  to evaluate Rego and reuses the admission fixtures.
- Kyverno chart 3.10.0 is checksum-pinned, and the 1.20.0 controller and hook
  images are digest-pinned. Helm lint, Helm and Kustomize policy parity, Bash
  syntax and default deployment input parity passed locally.
- See the [admission guide](infra/kubernetes/admission/README.md) for activation,
  rollback and dual-remote feature branch publishing. Full regression runs in
  GitHub Actions.
- Kyverno started on existing Kind and accepted the policy object. The smoke
  test timed out waiting for policy readiness before submitting either
  workload. The disposable namespace was deleted. Admission decisions and
  live Argo CD sync remain unverified.

## Cost monitoring

- `feature/cost-monitoring` extends `feature/admission-policies` at `e4095f1`.
  The opt-in [OpenCost profile](infra/kubernetes/cost-monitoring/README.md)
  reuses Prometheus and Grafana for local CPU and RAM request estimates per
  running pod. It supports Helm, Kustomize, and a scoped Argo CD project.
- The bounded render smoke passed Helm lint, default render parity, enabled
  Helm and Kustomize checks, and Argo CD references. CI runs policy regression.
  Live metrics and Argo sync remain unverified. The profile requires Istio
  to be disabled.

## Chaos engineering

- `feature/chaos-engineering` extends `feature/cost-monitoring` at `3443b99`.
  The [opt-in drill](infra/kubernetes/chaos/README.md) pins Litmus 3.0.0,
  scopes deletion to one named app pod, and requires a Ready replacement.
- Default Helm render parity and the opt-in render passed. Existing Kind
  accepted the experiment after the app rolled out. The Job completion wait
  timed out, so pod deletion, recovery and live Argo sync remain unverified.
  The disposable namespace was deleted. The ChaosResult CRD remains installed.
  CI covers server-side manifest validation.

## Load testing

- `feature/load-testing` extends `feature/chaos-engineering` at `b85730f`.
- The pinned k6 smoke test uses the existing dashboard and metrics endpoints
  with disposable loopback serving and SQLite data. Existing CI covers regression.
- The pinned k6 download timed out. The 30-second workload remains unverified.

## CI optimization

- `feature/ci-optimization` extends `feature/load-testing` at `2890719`.
- CI caches Python dependencies and Docker build layers, refreshes OS security
  updates on every build, and runs static infrastructure validation in parallel.
  Superseded CI and push-triggered release dry runs cancel within their ref.
- actionlint and targeted workflow parity checks passed. Hosted cache behavior
  and timing remain unmeasured.

## Final system validation

- `feature/final-validation` extends `feature/ci-optimization` at `8bb63c6`.
  The [validation report](reports/final-validation.md) records the live checks
  and remaining limits. The probes reused the existing Kind cluster.
- Fixed Kong route regex syntax and the Litmus init container's UID. Live Kong
  routing, authentication, throttling and metrics passed. The Litmus Job
  recorded a pass and verified the replacement pod's readiness.
- Verified Kyverno admission decisions and corrected the readiness check in
  the runbook. k6 passed with 600 successful requests and 12.91 ms p95.
- Argo Rollouts promoted a PostgreSQL-backed canary after three successful
  Prometheus measurements. Istio weights moved from 80/20 to 100/0. Abort
  and rollback remain unverified for this profile.
- OpenCost passed server dry-run validation. The uncached image pull timed out,
  leaving runtime metrics unverified. Full regression runs in GitHub Actions.
