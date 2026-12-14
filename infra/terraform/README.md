# Terraform platform bootstrap

Terraform provisions infrastructure on an existing Kubernetes cluster. The
local verification script creates its own disposable Kind cluster. The existing
[disaster-recovery cluster provisioner](../disaster-recovery/terraform/main.tf)
remains available for the recovery drill.

| State scope | Terraform ownership | Argo CD ownership |
| --- | --- | --- |
| `platform` | `argocd` namespace, Argo CD Helm release and controller installation | Application reconciliation |
| `development` | `idea-development` namespace, resource quota, default-deny network policy and scoped GitOps registration | Development workloads from the pinned Git revision |
| `staging` | `idea-staging` namespace, separate quota, default-deny network policy and scoped GitOps registration | Staging workloads from the separately pinned Git revision |

The namespace module applies Pod Security Admission. The environment
namespaces enforce `restricted`. The Argo CD namespace enforces `baseline`
and audits `restricted`. The application chart adds workload-specific
NetworkPolicies. Network policy isolation requires an enforcing CNI.
Development and staging can share a cluster and controller, with independent
namespace quotas and state. Use separate clusters and state directories
when the environments require separate trust boundaries.

The GitOps seed module reuses the repository's project resource allowlist and
Helm source path. Each AppProject allows one repository and one namespace.
Terraform places the initial Application and AppProject in Argo CD, while
Argo CD deploys the repo's Kubernetes resources. Promote a new commit by
changing only the target environment's revision. Manual sync is the default.
Development can opt into automated sync and self-heal. Terraform leaves
pruning to an explicit Argo CD operation.

Argo CD 3.2.0 uses chart version 9.1.4. The platform release uses an internal
ClusterIP service, disables the built-in admin account, and keeps the CRDs
on uninstall. Operate through Kubernetes RBAC, or configure SSO and trusted
TLS for a shared installation. The Helm provider manages release lifecycle.
Use GitOps and Kubernetes tooling to inspect drift inside managed releases.

## State and credentials

Terraform 1.15.9, Kubernetes provider 2.38.0, and Helm provider 3.1.1 are pinned.
Both roots track provider checksums. The wrapper uses a local backend with
separate state and provider directories for each scope. Set a private
operator-owned directory outside the checkout, backed by a disk you can secure
and back up. Keep the scope's state and `cluster-uid` marker together. Terraform
locks each local state during a write. Bring a separate state directory for
each cluster. Team deployments should select a backend that provides shared
locking, encryption and access controls before collaborating on state.

Supply a kubeconfig from outside the checkout. The wrapper checks the selected
context against the expected `kube-system` namespace UID before operations
that can read or change live resources and binds state to that UID. Terraform
rechecks the UID during planning. The repository ignores Terraform state,
saved plans, local variable files and kubeconfigs. GitOps only receives
public image and repository references. Provision Grafana, PostgreSQL and any
AI credentials out of band using the existing Kubernetes guides. Keep state
and plan artifacts private regardless of whether a configuration references
secrets directly.

## Operate

Start with a clean cluster for a new platform install. Load the app image
into Kind before using the development example. For staging, replace the
example digest and provision the Secrets for the streaming profile before
sync. Use separate settings and credentials for each namespace.

```bash
export IDEA_TF_KUBECONFIG=/absolute/path/to/cluster.kubeconfig
export IDEA_TF_CONTEXT=kind-example
export IDEA_TF_CLUSTER_UID="$(kubectl --kubeconfig "$IDEA_TF_KUBECONFIG" \
  --context "$IDEA_TF_CONTEXT" get ns kube-system -o jsonpath='{.metadata.uid}')"
export IDEA_TF_STATE_DIR="$HOME/.local/state/idea-finder/terraform-example"
export IDEA_TF_CONFIG_DIR="$HOME/.config/idea-finder/terraform-example"

install -d -m 0700 "$IDEA_TF_STATE_DIR" "$IDEA_TF_CONFIG_DIR"
install -m 0600 infra/terraform/examples/development.tfvars.example \
  "$IDEA_TF_CONFIG_DIR/development.tfvars"
install -m 0600 infra/terraform/examples/staging.tfvars.example \
  "$IDEA_TF_CONFIG_DIR/staging.tfvars"
# Edit the per-environment settings before applying.
for scope in platform development staging; do
  infra/terraform/tf.sh "$scope" init
  infra/terraform/tf.sh "$scope" validate
  infra/terraform/tf.sh "$scope" plan
  infra/terraform/tf.sh "$scope" apply
done
```

Bring up the platform before an environment. Remove a disposable environment
before its platform. Terraform owns each environment namespace, so
destroying that scope also deletes namespace-scoped workloads, claims and
Secrets. Back up relevant data before any authorized teardown. The drill
deletes only the cluster it created after verifying the node identity.

## Verification

```bash
terraform fmt -check -recursive infra/terraform
infra/terraform/scan.sh
# Requires a pinned Terraform version and the existing local app image.
IDEA_FINDER_IMAGE=idea-finder:local timeout 900 infra/terraform/check.sh
```

The drill can reuse cached Argo CD and Redis images. Pre-pull the image
references in CI when registry throughput is low. Use a digest-pinned
`IDEA_TF_NODE_IMAGE` to select a compatible cached Kind node.

The drill plans, applies and validates three independent states. It checks
Argo CD reconciliation, changes a Terraform-owned namespace label, verifies
the drift plan and repairs it. It then destroys both environment scopes
and the platform, checks that staging survives development destruction,
and recreates the platform and development with new namespace identities.
The Trivy gate scans both committed Terraform roots and the rendered
GitOps seed chart using the embedded checks in Trivy 0.77.0.

## Local AWS

The opt-in [LocalStack root](../localstack/README.md) shares the Terraform
runner and state layout. It provisions an independent local AWS emulator and
does not need a Kubernetes cluster.
