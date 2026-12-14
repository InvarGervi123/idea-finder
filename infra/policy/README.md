# Infrastructure policy

Run `infra/policy/check.sh` from the checkout with Python 3, Git, Conftest
**0.62.0** (bundled OPA **1.6.0**), Helm **3.21.1**, and kubectl **1.35.0**
on PATH. [GitHub Actions](../../.github/workflows/ci.yml) verifies the SHA-256
of the Linux x86-64 tool downloads before running this gate. The gate renders
locally and reads checked-in Terraform source. It needs no cluster, cloud
credentials, provider plugins, or Terraform state.

- Kubernetes checks cover the raw Argo CD manifests, standalone tracing, both
  application Kustomize overlays, and the chart rendered with its default
  values, every bundled profile, delivery values, and a representative GHCR
  release image. The release digest used for rendering is synthetic.
- Pod and controller templates, including Jobs and CronJobs, must disable host
  namespaces, hostPath volumes, privilege escalation and privileged containers.
  Containers need a read-only root filesystem, non-root execution, an allowed
  seccomp profile, and all capabilities dropped. CPU and memory requests and
  limits must be positive for regular and init containers. Kubernetes disallows
  resource settings on ephemeral containers, so their checks cover security and
  images.
- Image policy uses an exact repository allowlist. It accepts the local
  `idea-finder:local` development image, version tags or digests for approved
  Docker Hub dependencies, the approved Argo CD image at an explicit version
  tag, and digest-pinned project images from GHCR.
- Terraform checks cover public S3 ACLs and incomplete public access blocks,
  unencrypted SQS queues, public or unencrypted RDS configurations, world-open
  security group ingress, and Helm releases from unapproved chart sources.

## Exceptions

Add a record to [exceptions.json](data/exceptions.json) with the exact rule ID
and target from the denial, source file, accountable owner, reason, and expiry.
For checked-in inputs use the repository-relative path. For a Helm or Kustomize
render use `rendered/<filename>` from [check.sh](check.sh). A Kubernetes
target uses `default` when a manifest omits its namespace. The following is
an example record and is inactive.

```json
{
  "rule": "K8S_RESOURCES",
  "target": "k8s/Deployment/default/idea-app/containers/app",
  "file": "rendered/default.yaml",
  "owner": "platform",
  "reason": "Temporary resource migration tracked in issue #123",
  "expires": "2030-01-01"
}
```

The exemption matches that rule, target and source exactly. Matching findings
appear as warnings. An exception expires at midnight UTC at the start of the
specified date. Invalid and expired entries fail the gate. Review exception
changes alongside the affected manifests and remove entries once resolved.

## Verification and scope

The local gate passed eight Rego tests, 1,056 Conftest checks on compliant
Kubernetes inputs and 40 on ten checked-in Terraform files. The insecure CronJob
and Terraform fixtures exited with policy denials covering all expected rule
IDs (22 and seven findings, respectively). Bash syntax, workflow lint, and Git
whitespace checks passed.

This is a CI source gate. Terraform expressions, indirect module inputs,
provider defaults, deployed state and cross-resource relationships such as
whether every bucket has a companion public access block are outside its
evaluation. The gate checks the Terraform source for the Argo CD chart
configuration. Upstream Argo CD chart workloads, runtime admission, image
signatures, and whether version tags are immutable are outside its scope.
Existing hosted CI owns the full application and infrastructure regression.
