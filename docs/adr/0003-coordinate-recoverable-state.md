# ADR 0003: Coordinate app, model and artifact recovery

**Status** Accepted

The existing external publisher archives app SQLite and deployment configuration.
Retain that recoverable unit. The model registry, model weights and local raw and
processed files need separate restricted backups. Fence writers for coordinated
checkpoints and verify the restored artifact and model digests before resuming
managed ingestion.

Helm rollback changes the workload revision. MLOps rollback changes subsequent
managed inference. Either leaves historical classifications intact. An offline
database restore returns durable app state to a previous checkpoint. A single
storage-volume snapshot could simplify coordination when the platform supports
consistent snapshots, but would still need an external copy to survive volume loss.
