# Terraform infrastructure verification

Base `8aa3a9bbee495c44e988a2c38861b249716bf873` on
`feature/kafka-event-streaming`. Validation used Terraform 1.15.9, Kind 0.33.0
and the cached Kubernetes 1.37.0 node from the disaster-recovery configuration.
Providers initialized from the checked-in signed lockfiles. The drill used
local resources and teardown was limited to its disposable cluster.

| Check | Local result |
| --- | --- |
| Static and regression checks | Recursive Terraform formatting and both root validations passed. The existing suite reported 40 passed and 1 PostgreSQL integration test skipped without a database fixture. Ruff, mypy, Compose and Ansible syntax, workflow parsing and Git whitespace checks passed. |
| IaC security | Trivy 0.77.0 checked the platform and environment roots and the Helm seed template rendered with its scan fixture. It reported zero high or critical findings. |
| Platform and environment applies | Platform added two Terraform resources. Development and staging each added five. All three returned exit 0 on their immediate follow-up plans. The wrapper rejected an incorrect cluster UID. |
| Argo CD | Development synced automatically and staging synced after an explicit Argo CD operation. Both were Healthy at the pinned revision and completed their PostSync hook. Each AppProject was scoped to its own environment and allowed only the configured repository. |
| Drift | Changing the development namespace label produced plan exit 2 in development and exit 0 in staging. Terraform repaired the label, after which development returned exit 0. |
| Destroy and recreation | Destroying development preserved the staging namespace UID. Terraform then destroyed staging and the platform. A fresh platform and development apply on the same isolated cluster produced new namespace UIDs and another successful Argo CD PostSync. |
| Registry recovery | The first disposable platform apply timed out waiting for a cold Argo CD image pull. The isolated cluster was cleaned up. The next drill preloaded the same chart images from the local Docker cache. |

See the [bootstrap guide](../infra/terraform/README.md#verification) for the
architecture and reproduction commands. State is local and scoped to the
target cluster. The drill operates on a single-node Kind cluster using
synthetic application workloads. Runtime policy enforcement, shared
production state and an SSO installation remain outside this validation.
