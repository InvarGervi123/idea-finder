# Kafka verification

Base `363f18fc72385a12779ddf4219d5557d80481d4f` on
`feature/postgresql-infrastructure`. Local Docker and Kind supplied all
infrastructure. Verification used synthetic analysis and made no paid API calls.

| Check | Observed result |
| --- | --- |
| Tests and static checks | 40 existing tests passed. The PostgreSQL-only test skipped in the standard run and passed in the database drill. Ruff lint and formatting, strict mypy, dependency checks, Compose and Ansible validation, Helm lint, and the pinned Prometheus config check passed. |
| Kafka transport and replay | Apache Kafka 4.1.2 started in KRaft mode. Two group members processed separate partitions. A fresh group replayed both records and PostgreSQL reported two deduplicated events. A real Kafka message carried the producer's W3C parent to the consumer span. |
| Crash and dead letters | A process exited after PostgreSQL committed and before the Kafka offset commit. The restarted group processed the same record using its durable receipt. Analysis failures exhausted three attempts. Invalid JSON and a NUL-containing identity were rejected. All three dead letters recorded reason, offset and digest. |
| Outage | Publishing failed within the delivery deadline while Kafka was down. The worker retained liveness, reported readiness 503, recovered without container replacement, and retained the test group's committed offsets after broker-container recreation. |
| PostgreSQL | The regression drill applied both schema migrations, exercised concurrent writes and a transactional rollback, restored and compared the database including a populated receipt table, and verified outage recovery. |
| Kind and Argo CD | Kustomize passed Kubernetes server validation. Argo CD rendered the Helm profile from local Git fixture revision `7b975cdf04702f2db29ccdb4e8e6df085026967a`, reached Synced and Healthy, and passed PostSync including a live Prometheus worker scrape. The producer Job published four sample records. Workers stored four receipts. Broker and database pod replacement retained their claims, and the dashboard export matched after recovery. |

See the [architecture and reproduction guide](../infra/kafka/README.md).
The bundled broker has a single replica and private plaintext transport.
Multi-broker failover, TLS/SASL, and real provider analysis remain unverified.
A crash after a dead-letter acknowledgement can yield another dead letter
with the same locator key. Kafka log retention bounds original-message redrive.
