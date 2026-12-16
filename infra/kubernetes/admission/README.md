# Opt-in workload admission

Install Kyverno 1.20.0 with Helm chart 3.10.0 on the target cluster before
activating the policy. The controller profile runs only admission and pins
the controller, init container and Helm hook images by digest. If the cluster
already runs a compatible Kyverno release, reuse that installation and confirm
its resource filters cover the workloads you want to enforce.

```sh
curl -fsSL --max-time 30 https://kyverno.github.io/kyverno/kyverno-3.10.0.tgz -o /tmp/kyverno-3.10.0.tgz
printf '%s  %s\n' 55961392dc0821eb367323f0e9585c061dd4407ef7ada921bd56ea1642c2a301 /tmp/kyverno-3.10.0.tgz | sha256sum -c -
helm upgrade --install kyverno /tmp/kyverno-3.10.0.tgz -n kyverno --create-namespace \
  -f infra/kubernetes/admission/kyverno-values.yaml --wait --timeout 2m
```

Create the workload namespace through your normal deployment path, then use
one policy installation method.

- Helm `helm upgrade --install idea-finder-admission infra/kubernetes/admission/chart -n idea-finder`
- Kustomize `kubectl kustomize --enable-helm infra/kubernetes/admission | kubectl apply -f -`
- Argo CD Apply the updated `infra/kubernetes/argocd/project.yaml` and
  `infra/kubernetes/argocd/application-admission.yaml`, then sync the separate
  `idea-finder-admission` Application manually.

The namespaced policy denies insecure Pod and workload template creates and
updates, including ephemeral container updates. It covers host isolation,
privilege, escalation, root filesystem, capabilities, effective non-root and
seccomp settings, and positive CPU and memory requests and limits. Resource
requirements apply to regular and init containers. The existing Conftest gate
evaluates the shared fixtures, image sources, manifest exceptions, and
Terraform. Conftest exceptions are scoped to CI. Verify injected sidecars and
init containers against the admission rules before enabling this in a namespace
that uses injection.

For a server dry-run smoke check, install the chart into a disposable namespace
on an existing local cluster and wait for Kyverno's readiness field:

```sh
kubectl -n <namespace> wait namespacedvalidatingpolicy/idea-finder-workload-security \
  --for=jsonpath='{.status.conditionStatus.ready}'=true --timeout=30s
```

Submit `infra/policy/fixtures/admission-compliant.yaml` and
`infra/policy/fixtures/insecure.yaml` with
`kubectl -n <namespace> create --dry-run=server -f <fixture>`. Expect the Pod to
pass and the CronJob to be denied with `K8S_POD_ISOLATION`, the first failing
validation for this fixture. The Conftest gate checks the full set of expected
violations.

To disable enforcement, uninstall the policy Helm release, delete the
Kustomize-rendered policy, or delete the Argo CD Application with cascading
deletion. Remove the policy before retiring a dedicated Kyverno controller.

## Publishing feature branches

Use OpenTechIL/idea-finder as `origin` and InvarGervi123/idea-finder as
`fork` (add it with
`git remote add fork https://github.com/InvarGervi123/idea-finder.git`).
Push the feature branch to origin first. Compare both repositories with
`git ls-remote --heads <remote> 'refs/heads/feature/*'`. Push each missing
branch from its verified origin SHA with
`git push fork <origin-sha>:refs/heads/<feature-branch>`. Keep existing fork
refs and report SHA mismatches for review. Query both remotes after pushing to
verify SHA equality. Limit synchronization to feature branches and use
non-force pushes.
