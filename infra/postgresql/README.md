# PostgreSQL operations

SQLite is the default application backend. Set `IDEA_FINDER_DB_BACKEND=postgresql`
for the PostgreSQL dashboard, ingestion, collection and data-quality operations.
Set `IDEA_FINDER_PG_DSN_FILE` to a libpq connection string file or use
`IDEA_FINDER_PG_DSN` for a credential-free connection string. Supply the password
in `IDEA_FINDER_PG_PASSWORD_FILE`. For a remote server, configure
`sslmode=verify-full` and an appropriate `sslrootcert` in the connection string.
The existing `IDEA_FINDER_DB` path still locates the separate SQLite model
registry. Its lifecycle and backups remain covered by the existing SQLite runbooks.

`idea-finder migrate` applies the schema before a rollout if desired. Normal
entry points also migrate on startup. PostgreSQL records schema versions in
`schema_migrations` and serializes migrations with a transaction-scoped advisory
lock. A failed migration rolls back its schema and version row together. Preserve
the version 1 statements and append future migrations. Switching backends
opens a separate data store. Existing SQLite history requires a separately
planned data transfer.

The bundled database uses a non-superuser application owner and SCRAM
authentication. The application and archive jobs mount only the application
password. The bootstrap admin credential is available to the database pod only.
For existing data directories, update database passwords with PostgreSQL role
management before refreshing mounted credentials and restarting clients. Backup
and restore jobs run as the application owner. The bundled profiles assume an
isolated private network and use unencrypted database transport. Enable verified
TLS when deploying across a trust boundary.

The pool defaults to four connections per application process, with one
initial connection and a one-second checkout deadline. Set
`IDEA_FINDER_PG_POOL_SIZE` between 1 and 32 and size the total across workers,
ingestion, monitoring and maintenance below PostgreSQL's connection limit
(40 in the bundled deployment). Ingestion holds one connection per active
classification and serializes classifications by provider to protect both
identity constraints. Queries have a five-second statement timeout. The
dashboard reports 503 for transient database failures and stays live during
an outage. Prometheus scrapes the pool size, available connections, waiters,
capacity and database readability from the existing app endpoint. The
provisioned Grafana dashboard plots them. OpenTelemetry keeps the existing
trace relationships and tags PostgreSQL spans with `db.system.name=postgresql`.

## Docker Compose

Put both password files under an operator-owned directory with mode `0700`.
Compose file-backed secrets are bind mounts. Make the files readable by the
container UIDs, for example with mode `0444` inside the private directory.
Generate separate random credentials and pass their absolute paths through
`POSTGRES_ADMIN_PASSWORD_FILE` and `POSTGRES_APP_PASSWORD_FILE`.

```bash
docker compose -f compose.yaml -f compose.postgresql.yaml up -d --build app
docker compose -f compose.yaml -f compose.postgresql.yaml run --rm -T postgres-archive backup
```

Add `-f compose.tracing.yaml` for the existing trace stack and use the monitoring
profile and Grafana secret from the main Compose configuration. PostgreSQL
traffic stays on an internal network without a published port. Data and archives
use separate named volumes. For daily scheduling, install the supplied systemd
service and timer, adjust the working directory to the actual checkout, and use
the same Compose project and `.env` configuration as the running stack.

## Kubernetes and Argo CD

Create the target namespace, create `idea-finder-postgresql` with
`admin-password` and `app-password` from files and provision the existing
Grafana Secret. Supply the application image via an immutable digest for a
shared cluster. The StatefulSet and CronJob run as non-root with retained
claims and a database NetworkPolicy. Use a CNI that enforces NetworkPolicy.

```bash
helm upgrade --install idea infra/kubernetes/chart -n idea-finder \
  -f infra/kubernetes/profiles/postgresql.yaml --set-string app.image="$APP_IMAGE" \
  --wait --timeout 5m

kubectl kustomize infra/kubernetes --enable-helm > postgresql-manifests.yaml
# Set the approved application image digest in the rendered deployment before applying.
kubectl -n idea-finder apply -f postgresql-manifests.yaml
```

For Argo CD, apply the scoped AppProject and Application under
`infra/kubernetes/argocd/`, set the application image and sync the desired Git
revision. The PostSync Job checks PostgreSQL availability through the app and
checks its Prometheus metrics. The CronJob runs daily at 02:17 UTC and retains
seven days by default. Configure the data and archive storage classes or
existing claims before the first sync. Archive Jobs can also be started from
the CronJob with `kubectl create job --from=cronjob/idea-postgresql-backup NAME`.

## Restore and retention

Each published generation contains a custom-format `pg_dump` and SHA-256
manifest. The archive command verifies the dump catalog before publication.
Copy completed generations to trusted independent storage. A Compose host or
Kubernetes storage failure can affect both local claims. Restricted permissions
and checksums protect local access and detect corruption. Encrypt and control
access to independent backups because they contain application data.

Restore into a fresh isolated PostgreSQL database owned by the app role, with
app clients disconnected. Point the archive container at the target via
`PGHOST`, `PGDATABASE`, `PGUSER`, `PGSSLMODE` and `PG_PASSWORD_FILE`, and make the
chosen generation available on its backup mount. Run `archive.sh restore
GENERATION` using the pinned PostgreSQL image. Restore checks the checksum and
empty public namespace and applies the dump in one transaction. Verify the
schema history and compare exports before directing clients to the target.

In Compose, override the target database with
`docker compose -f compose.yaml -f compose.postgresql.yaml run --rm -T -e PGDATABASE=ideas_restored postgres-archive restore GENERATION`
after provisioning an empty `ideas_restored` database. In Kubernetes, clone the
CronJob pod template into a one-off Job, set the same target environment and
replace its args with `[restore, GENERATION]`. For a target on a separate
server, grant the one-off restore Job egress to that server and provision the
target credential separately.

This deployment provides one PostgreSQL instance per release and logical
backup recovery. It has no automatic database failover or point-in-time
recovery. Test your storage and off-host retention against your own recovery
objectives.

## Reproduce the checks

```bash
python -m pip install -e '.[dev]'
pytest -q
ruff check .
ruff format --check .
mypy
docker build -t idea-finder:local .
timeout 180 infra/postgresql/check-compose.sh
# With the image loaded and Argo CD running on a local Kind cluster:
timeout 440 infra/postgresql/check-kubernetes.sh kind-idea-ci
```

The Compose drill uses a disposable project and a loopback-only database
port for real PostgreSQL tests. It exercises a two-pool, four-thread, 32-write
workload, migration replay, transactions, integrity, archive recovery and
database-container replacement. The Kubernetes drill uses a restricted
temporary namespace and a local Git snapshot for an Argo CD sync.
