# Local Argo CD continuous delivery

The existing Idea Finder Helm chart powers two namespaces on one Kind cluster.
Each application reconciles a separate Git branch. Staging follows `staging`.
Production-like follows `production`. The same candidate commit, including
chart values and hook code, reaches both environments. The watched Git revision
contains `values-delivery.yaml`, including the app and service image references.

```text
Git staging ref -> Argo CD -> idea-staging -> PostSync evidence
                                                  |
                                        exact-commit promotion
                                                  |
Git production ref -> Argo CD -> idea-production <-+
```

The local drill creates a private bare Git repository. A restricted Pod serves
a read-only snapshot over Git's native protocol, on a ClusterIP reachable only
from Argo's repo server. A post-receive hook publishes a fresh repository snapshot
atomically following a successful Git push and requests an Argo cache refresh. If publication fails after Git
accepts the ref update, run `publish.sh KIND_CONTEXT BARE_GIT_DIRECTORY` to retry. No deployment refs are created in
the GitHub repository. Each namespace has its own app, SQLite PVC, Ollama,
Prometheus, Grafana and separately provisioned Grafana password.

## Run the drill

Requires an explicit Kind context, Docker, Git, kubectl, Python and curl.
The application image and tagged local Ollama, Prometheus and Grafana images
must already be loaded into Kind. The drill uses `imagePullPolicy: Never`
for those workloads. The existing Compose smoke run builds the app and pulls
the pinned service images. Tag digest-only pulls with their matching tags before
loading. The workflow's Kind step shows the equivalent import commands.

```sh
docker compose --env-file .env.example build app
kind load docker-image --name chaoslab idea-finder:local ollama/ollama:0.40.21 \
  prom/prometheus:v3.13.6-distroless grafana/grafana:13.3.2
infra/kubernetes/argocd/delivery/install.sh kind-chaoslab
infra/kubernetes/argocd/delivery/drill.sh kind-chaoslab
```

Run the installer once on a cluster without Argo CD. It verifies the upstream
v3.2.0 manifest checksum and installs the controller into `argocd`. It uses a
15-second poll without jitter for a bounded local exercise. The installer refuses
to overwrite an existing Argo namespace or Application CRD. If Argo CD is
already installed, check its Git polling configuration and skip that command.
The drill refuses to overwrite existing delivery resources. It deletes its
environments on exit and leaves Argo installed. Set `GITOPS_KEEP=1` to retain
successful drill environments and the local worktree for inspection.

## Operate and troubleshoot

- Read Argo's Application status and sync results from `argocd`. Inspect
  `job/idea-staging-release-check` or `job/idea-production-release-check` after a
  failed PostSync. Successful jobs are removed, while the sync result retains the
  hook outcome. The next sync replaces a stale hook job.
- The hook checks app liveness, SQLite readiness, dashboard and metrics, local
  Ollama tags, a live Prometheus scrape, Grafana health and anonymous access
  denial. A synthetic demo import checks SQLite processing in scratch space.
  It uses no production secrets and does not write synthetic findings into the
  application PVC.
- The promotion command verifies a healthy sync and a successful named PostSync
  job for exactly the fetched staging SHA. The local bare remote repeats the
  check in its pre-receive hook. Only fast-forward production updates are allowed.
  A failed validation leaves the production ref on its last accepted commit.
- A selective self-heal skips PostSync. If it replaces the latest operation
  result before promotion, run a full sync of the same staging revision in
  Argo CD to generate fresh hook evidence. The gate fails closed while that
  evidence is absent.
- Undo a change with `git revert` on staging. Wait for the new revert SHA to
  sync and pass PostSync, then use `promote.sh KIND_CONTEXT WORKTREE REMOTE`.
  This keeps both the failed change and its reversal in Git. It rolls back
  workload configuration while retaining PVCs. An app database restore and
  an MLOps model rollback are separate operations.
- To remove retained environments, delete the two Application objects before
  deleting their namespaces and the local delivery AppProject and Git fixture.
  Namespace removal deletes local PVCs. Keep any required backups first.

## Security and scope

The AppProject allows one read-only source, the two named destinations, and
the resource kinds required by the chart. It excludes Secrets and cluster-scoped
resources. Namespaces enforce restricted pod security. Workloads and hooks run
without Kubernetes API tokens, and their service accounts lack Secret read
rights. Kubernetes mounts the Grafana passwords from namespace-local Secrets.
The hook has network access only to DNS and its own release endpoints.

The disposable controller installation uses upstream cluster-level privileges.
The Git fixture is intended for an isolated Kind cluster. A multi-user or
production deployment needs reviewed controller and operator roles, a protected
Git remote, immutable image references, managed secrets, TLS, and an enforcing
CNI. The local promotion hook cannot protect Git from someone who administers
its backing filesystem or edits Argo directly. Model inference quality and
human review remain subject to the independent MLOps workflow.

## Signed release images

The [release runbook](../../../release/README.md) verifies the published
image digest and creates image-only staging or rollback commits for this
delivery workflow. Production promotion uses the same exact-revision
PostSync gate.
