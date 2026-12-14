# PostgreSQL verification

Base revision `a492208` on `feature/distributed-tracing`. The checks used a local
Docker daemon and an existing local Kind cluster, with no paid resources.

| Check | Local result |
| --- | --- |
| Existing tests | 40 passed. The PostgreSQL-only test skips outside the isolated database run. |
| Static checks | Ruff lint and formatting, strict mypy (27 source files), pip dependency resolution, Compose and Ansible validation, Helm strict lint, Kustomize server dry run and Git whitespace checks passed. |
| Existing HTTP and tracing gates | The HTTP gate passed at concurrency 1 and 2. The Jaeger smoke test captured request and inference spans and verified app operation during a Collector outage and trace export after restart. |
| PostgreSQL integration | 1 passed on PostgreSQL 17.9. Two independent pools applied the migration concurrently, leaving one schema version. A four-thread, 32-attempt workload produced one insert and 31 skips. Concurrent snapshot updates had one winner. Unique constraint failure rolled back both writes, and pool exhaustion respected the checkout deadline. |
| Compose recovery | A verified logical archive restored into a fresh database. All six tables and the logical identity sequence state matched. Restore into a populated target was refused. Stopping PostgreSQL produced HTTP 503 for readiness and dashboard requests while liveness remained 200 and the scrape reported unreadability. Recreating PostgreSQL on its named volume recovered the same app container and reproduced the export byte for byte. |
| Kind and Argo CD | The Helm chart synced and was Healthy at local fixture revision `4b5c93a3aebf264b100fce028596866255bec9e6`. PostSync passed with monitoring enabled. A Job created from the backup CronJob produced an archive. After deleting the PostgreSQL pod, its replacement used the same PVC UID and returned an identical application export. |

See the [operations guide](../infra/postgresql/README.md#reproduce-the-checks)
for commands. The Kubernetes drill uses a local Git fixture and local application
image. Real production storage, off-host backup replication, TLS and failover
were outside these checks.
