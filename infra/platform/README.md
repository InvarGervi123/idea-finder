# Idea Finder developer platform

Run `infra/platform/platformctl.py PROFILE COMMAND` from your checkout with
Python 3.11 or later. The CLI uses workstation resources and requires no
cloud account or paid service.

| Profile | Target | Deployment |
| --- | --- | --- |
| `development` | Compose project `idea-development` on the local Docker socket | Minimal SQLite dashboard at http://127.0.0.1:8000 |
| `staging` | Namespace `idea-staging` on an existing local Kind cluster | Terraform registers the pinned revision; Argo CD reconciles it through Helm |

## Development onboarding

Install Docker Engine and the Compose v2 plugin. Use a Linux workstation with
access to `/var/run/docker.sock`. Install Python and the package in a virtual
environment for backup and recovery.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
export DR_PYTHON="$PWD/.venv/bin/python"

infra/platform/platformctl.py development doctor
infra/platform/platformctl.py development setup
infra/platform/platformctl.py development deploy
infra/platform/platformctl.py development health
infra/platform/platformctl.py development logs
```

Setup builds the app using Docker's cache. Deploy uses the existing image and
keeps the named database volume. Rerun setup after changing app code. For
a port override or optional local inference, copy `.env.example` to a file
outside the checkout and set `PLATFORM_COMPOSE_ENV` to its absolute path.
Use `COMPOSE_PROFILES=inference` in the file to enable Ollama. Keep
credentials out of this file because backup archives include it. Use the same
file settings for deploy and backup.

## Staging onboarding

Use an existing Kind cluster with a loopback API endpoint, kubectl, and the
[repository-pinned Terraform toolchain](../terraform/README.md). Setup installs
the Terraform-managed Argo CD controller or applies its existing state. If you
already manage Argo CD on the cluster, use its existing Terraform state or
select another existing Kind cluster. Helm is required for recovery.

```bash
export IDEA_TF_KUBECONFIG=/absolute/path/to/cluster.kubeconfig
export IDEA_TF_CONTEXT=kind-example
export IDEA_TF_CLUSTER_UID="$(kubectl --kubeconfig "$IDEA_TF_KUBECONFIG" \
  --context "$IDEA_TF_CONTEXT" get ns kube-system -o jsonpath='{.metadata.uid}')"
export IDEA_TF_STATE_DIR="$HOME/.local/state/idea-finder/staging-example"
export IDEA_TF_CONFIG_DIR="$HOME/.config/idea-finder/staging-example"

install -d -m 0700 "$IDEA_TF_STATE_DIR" "$IDEA_TF_CONFIG_DIR"
install -m 0600 infra/terraform/examples/development.tfvars.example \
  "$IDEA_TF_CONFIG_DIR/staging.tfvars"
```

Edit `staging.tfvars`. Set `revision` to the full SHA of the published Git
commit you want Argo CD to deploy. Keep `profile = "sqlite"` and set
`automated_sync = false` for manual staging sync. Build the image with
`development setup` if it is missing, then load it with
`kind load docker-image idea-finder:local --name example`. A digest-pinned
public image with `local_app_image = false` is also supported.

```bash
infra/platform/platformctl.py staging doctor
infra/platform/platformctl.py staging setup
infra/platform/platformctl.py staging deploy
infra/platform/platformctl.py staging health
infra/platform/platformctl.py staging logs
```

Review and approve Terraform's interactive plans during setup and deploy.
Deploy submits an Argo CD sync without pruning. Health exits nonzero while
reconciliation is pending and requires the pinned revision to be synced,
healthy, and verified by PostSync before checking the app endpoints.

## Backup and recovery

Use a private archive directory per profile. Put it on independent local
storage for recovery from workstation disk loss. Set `DR_BACKUP_MOUNT` to the
mountpoint when using a separate filesystem.

```bash
install -d -m 0700 /absolute/archive/development /absolute/archive/staging
infra/platform/platformctl.py development backup --store /absolute/archive
infra/platform/platformctl.py development recover --store /absolute/archive \
  --target idea-development-r-drill --confirm idea-development-r-drill
```

For staging, use `staging backup` and `staging recover` with a target such as
`idea-staging-r-drill`. Use a checkout whose chart matches the archived
deployment, with the archived image available. For Compose recovery on the
same workstation, fence and stop the source workload or free the archived
loopback port before starting the recovered project.

Recovery verifies the latest usable archive and restores into a fresh Compose
project or Kubernetes namespace. It checks database integrity and the
application endpoints before reporting success. A staging recovery is a
standalone Helm release. Re-enrollment in GitOps and traffic cutover are
operator actions. The [disaster recovery runbook](../disaster-recovery/README.md)
covers these steps and other state. The platform archive covers SQLite and
deployment configuration. For streaming staging, follow the
[PostgreSQL runbook](../postgresql/README.md).

## Command reference

| Command | Behavior |
| --- | --- |
| `doctor` | Check profile dependencies and target access |
| `setup` | Build the Compose app or initialize Terraform and install Argo CD |
| `deploy` | Start Compose and verify app readiness, or apply staging and submit GitOps sync |
| `health` | Check liveness and readiness and verify GitOps status in staging |
| `logs` | Show the latest 100 app log lines |
| `backup --store ABSOLUTE_PATH` | Publish a verified SQLite snapshot and configuration |
| `recover --store ABSOLUTE_PATH --target NAME --confirm NAME` | Restore into an explicitly confirmed fresh target |

Existing [LocalStack](../localstack/README.md), [Terraform](../terraform/README.md),
and [GitOps](../kubernetes/argocd/delivery/README.md) runbooks cover their
additional profiles and operations.
