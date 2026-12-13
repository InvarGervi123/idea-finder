# System integration verification

Verification on December 13, 2026 used disposable local environments and
synthetic input except where the prior live Ollama results are cited.

## Branch and interface review

The checked ancestry is linear across the feature layers. The following commit
IDs are the inherited feature heads in order:

| Layer | Head | Platform contribution |
| --- | --- | --- |
| Next stage | 4caefeb | Israeli collection, pilot and held-out examples |
| Evaluation | 6f2cecf | Ollama request reuse and deterministic scoring |
| DevOps | 6573821 | Compose, Gunicorn, Prometheus/Grafana, backups and Ansible |
| Reliability | 16edfb6 | Bounded dashboard and ingestion concurrency, fault drills |
| Security | de5fb91 | Safe rendering, strict model schema, runtime and supply-chain checks |
| Kubernetes | 0aa8a16 | Helm and scoped Argo CD templates |
| Disaster recovery | 7447024 | External verified generations and fresh-target restore |
| Resource optimization | 3c17c3b | Smaller image, minimal profiles and model residency |
| MLOps | f7e9e17 | Local registry, promotion, rollback, drift and human review |
| Data engineering | 8b0a78b | Raw retention, validation, quarantine, redaction and app SQLite writes |

The data-quality outputs lacked an inference consumer. The handoff now reads the
existing SQLite rows, applies the same data-quality predicate used by the CI
gate, then requires a promoted general-profile Ollama revision. Using the original
files or generating substitute public URLs would reopen the privacy boundary.
The legacy direct adapters still serve a distinct purpose. The two SQLite files
store different types of state. CI and the one-command Compose verification
reuse the same deployment smoke script. The intentionally duplicated Grafana
provisioning files are checked for byte parity.

External disaster recovery covers app SQLite and deployment configuration.
The registry, model files and data artifacts require separate backups. The gap
is documented in the recovery runbook and the corresponding ADR. An independent
online copy of the registry preserved the two live assessments and empty
deployment history. Copies of the mixed batch's raw, processed and quarantine
artifacts matched all three recorded SHA-256 digests.

## Current checks and observations

| Area | Verified locally |
| --- | --- |
| Python and data quality | 35 tests, Ruff, mypy, and the CI-equivalent clean batch gate |
| Integrated model path | A synthetic 24-case assessment used the existing evaluator and promotion checks. A failed data gate made zero inference requests. A synthetic Ollama 503 wrote zero result rows. Retry sent redacted text, stored one result and displayed it without an outbound source link. Replay made no inference request |
| Model rollback | The existing deterministic lifecycle test rejected a regression, handled identity mismatch, and restored the prior synthetic assessment |
| Compose | Built the image and ran the full default stack. The data gate accepted all four synthetic rows. The Ollama tags endpoint responded and Grafana's Prometheus proxy returned the four-row quality metric. SQLite backup and offline restore preserved the same three demo findings, four validated rows and quality report |
| Compose failure drills | Stopped Ollama, cut and restored its network, held a SQLite writer lock, filled a test tmpfs, and restarted the app. Each drill reached its expected recovered state |
| Kubernetes | Helm 3.21.1 and Kind Kubernetes 1.37.0. Strict lint and server-side validation passed. Full release with cached monitoring and Ollama images became healthy in 25 s. Prometheus saw four accepted rows. An unrelated pod could not reach the app and the app service account could not read secrets. A missing image failed in 26 s. Helm rollback took 7 s and pod replacement 4 s. The same claim, classification export and four quality rows survived |
| External Compose recovery | Restored all three demo findings from the newest usable point after detecting a missing and a corrupt generation. One later synthetic marker was lost by design. RTO 18.685 s and recovery-point age 1.138 s |
| External Kubernetes recovery | Reprovisioned Kind through Terraform and restored all three demo findings from the newest usable generation. One later synthetic marker was lost by design. RTO 75.059 s and recovery-point age 1.179 s |
| Configuration and security | Compose configuration, Ansible syntax, shell syntax, app read-only root, unprivileged runtime, log query privacy and local network boundaries passed. Trivy found zero secrets in the tested commit. The CycloneDX inventory listed 116 components. Both vulnerability advisory downloads timed out, so the locally rebuilt image has no local vulnerability verdict |
| HTTP budget | 120 successful requests at each of concurrency 1 and 2, with zero errors and p95 of 15.96 ms and 33.19 ms respectively |
| CI/CD | Local tests, fixture gate, HTTP budget, platform smoke, fault and configuration checks ran using the workflow's entry points. See hosted CI below. A live deployment through Ansible or Argo CD was outside this verification |

Fresh-target external drills used synthetic marker writes, local storage and
cached images. These timings do not establish production RTO or RPO. The Helm
drill used cached tags as overrides. The pinned default images were exercised
in Compose. The Helm monitoring check queried live Prometheus. Grafana
provisioning and proxy authentication were verified in Compose.

## Live model and data boundaries

The earlier [Ollama comparison](mlops-pipeline.md#qwen-comparison-on-the-same-held-out-fixture)
used installed Gemma and Qwen against 24 AI-reference records. Gemma scored
33.33% relevance accuracy and 50.00% F1. Qwen scored 70.83% and 66.67%.
Both missed the release thresholds. Neither was promoted and no general-profile
release is available for a real managed batch demonstration. The platform smoke
checks only Ollama service connectivity. Model quality and managed inference were
tested separately using the live benchmark and synthetic handoff respectively.

Human review remains pending. The original fixture and its label provenance
remain intact. No production municipal feeds, sensitive text redaction recall,
production ingress, storage failover or capacity were measured in these drills.

[Architecture and tradeoffs](../docs/architecture.md) ·
[Hebrew infrastructure guide](../docs/architecture.he.md)

The architecture diagram was checked against the implemented data paths.
A separate renderer check was unavailable because the temporary npm installation
failed with a connection reset.

## Hosted CI

[GitHub Actions run 49094567976](https://github.com/OpenTechIL/idea-finder/actions/runs/49094567976)
passed all three jobs at `ddf4ad3`. Both Python versions passed the tests, HTTP
budget and data quality gate. The hosted infrastructure job passed its image
vulnerability gate, Compose restore, fault drills and Kind rollout and rollback.
That advisory result applies to the image built by the hosted job.
