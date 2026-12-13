# Argo CD continuous delivery verification

On December 13, 2026, Argo CD v3.2.0 reconciled two isolated applications in
the existing `kind-chaoslab` cluster (Kubernetes 1.37.0). Both used the inherited
Idea Finder chart and cached application and service images. No local release
refs were pushed to GitHub. Both Applications finished the rollback at
`79e6000fafffd1f12c20d3e587e7577edb567e24`. A subsequent checked deployment
confirmed image references from the Git-tracked Helm profile. The retained
Applications were `Synced` and `Healthy` at
`c94c65e0b07ae6f2b1d1e150dd193c3e52289c52` with successful PostSync hooks.

## Measured local drill

These are elapsed wall-clock seconds from the scripted action to the observed
Argo status, rounded by the shell timer. They include Git publication where
applicable. They exclude cold public image pulls and installation of the Argo
control plane.

| Operation | Elapsed | Result |
| --- | ---: | --- |
| Initial staging deployment | 40 s | Synced, healthy, PostSync succeeded |
| Initial production-like promotion | 31 s | Same staging SHA reconciled and passed PostSync |
| Self-heal after staging replicas were scaled to zero | 5 s | Argo repaired the Deployment and the app became healthy without a Git change |
| Deliberately failing staging hook | 192 s | Failed PostSync. This run included a delay in Argo's cached Git ref, followed by a refresh through the publisher |
| Staging recovery after reverting the failed commit | 17 s | Reverted commit synced and passed PostSync |
| Healthy staging revision | 19 s | Git publication refreshed Argo and automated PostSync passed |
| Healthy production promotion | 20 s | Production advanced to the exact accepted revision |
| Git rollback through staging and production | 35 s | Both environments synced the revert and passed PostSync |
| Git-tracked image reference adopted in staging | 18 s | Candidate tag reached the app with its original SQLite claim and export |
| Same image reference promoted into production-like | 18 s | The same Git SHA reached production-like with unchanged stored data |

The original static HTTP fixture failed Argo's ref discovery with an unexpected
EOF. Switching to native Git resolved that failure. Ref updates were visible to
the repo server before Argo used them. The final publisher atomically switches
the Git snapshot and requests a hard refresh. Argo remains responsible for the
sync. Its resource-selective self-heal repairs drift without running PostSync.
The release gate requires full hook evidence and therefore fails closed if a
partial operation replaces it.

## Checks and failure handling

- PostSync verified app health and SQLite readiness, dashboard and metrics,
  real Ollama API reachability, a Prometheus scrape, Grafana database health,
  anonymous dashboard denial, and a synthetic ingest/export using disposable
  SQLite. No hosted or paid inference was invoked.
- The two app PVCs had different UIDs. A three-row demo export and the original
  app PVC UID survived staging drift, the failed release and Git revert, and
  the production promotion and rollback.
- The programmatic gate and the bare repository's pre-receive hook both
  rejected the failed staging commit. The production ref remained on the last
  accepted revision while staging was failing.
- The AppProject rejected a destination outside the two allowed namespaces.
  The tested workload service accounts could not read Secrets. Distinct
  namespace-local Grafana credentials were mounted as files. Staging could
  reach its own Ollama service and could not reach the production app service.
- The complete local Python suite passed 36 tests, Ruff and mypy. Helm strict
  lint passed with hooks enabled and disabled. The GitHub workflow reuses the
  existing disposable Kind cluster and extends its checks with the real Argo
  installation and delivery drill.

The image-change check used a different local tag pointing to the same cached
image contents. It verifies Git control of the workload image reference and
reconciliation. Binary-upgrade compatibility remains untested.

These results apply to local Kind, the chart's two namespaces and synthetic
records. The local fixture is private and read-only on the network but uses
unencrypted Git protocol. The upstream Argo controller retains cluster-level
permissions. Production Git credentials, multiple administrators, signing,
TLS, image registries, cloud failover and load were outside this test. The
Ollama probe checked connectivity and did not assess or promote a model.
The original MLOps labels remain AI references pending human review.

[Runbook and architecture](../infra/kubernetes/argocd/delivery/README.md)
