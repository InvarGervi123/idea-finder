#!/usr/bin/env bash
set -euo pipefail

context=${1:?Pass the Kubernetes context}
namespace=${2:?Pass the application namespace}
kube=(kubectl --context "$context" --namespace "$namespace")
version=v1.11.0
release="https://github.com/argoproj/argo-rollouts/releases/download/$version"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

curl -fsSL --max-time 30 "$release/install.yaml" -o "$scratch/install.yaml"
curl -fsSL --max-time 30 "$release/namespace-install.yaml" -o "$scratch/namespace-install.yaml"
(cd "$scratch" && sha256sum -c - <<'SUMS'
8ba1b15e22b4d1a38b12893af295fa803a925ac456aac8dda97f7149fdddcffc  install.yaml
5b7c4b57e77b7b3965cee81ab5b7e5a888ec44aa10d6ee9450cf721478a74957  namespace-install.yaml
SUMS
)

# The full install asset supplies the CRDs. The namespaced controller does not
# need the separate aggregate ClusterRoles for Kubernetes user access.
awk 'BEGIN {RS="\n---\n"; ORS="\n---\n"} /\nkind: CustomResourceDefinition\n/' \
  "$scratch/install.yaml" > "$scratch/crds.yaml"
awk 'BEGIN {RS="\n---\n"; ORS="\n---\n"} !/\nkind: ClusterRole\n/' \
  "$scratch/namespace-install.yaml" > "$scratch/controller.yaml"
cat > "$scratch/kustomization.yaml" <<YAML
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: $namespace
resources: [controller.yaml]
images:
  - name: quay.io/argoproj/argo-rollouts
    newTag: $version
    digest: sha256:33929dffd2f74bb328e16b0575c821a5afcee0c032465145b6ffd2ba491212fb
patches:
  - target:
      kind: Deployment
      name: argo-rollouts
    patch: |-
      - op: add
        path: /spec/template/metadata/labels/sidecar.istio.io~1inject
        value: "true"
      - op: replace
        path: /spec/template/spec/containers/0/imagePullPolicy
        value: IfNotPresent
      - op: add
        path: /spec/template/spec/securityContext/seccompProfile
        value: {type: RuntimeDefault}
YAML

"${kube[@]}" get namespace "$namespace" >/dev/null
"${kube[@]}" apply --server-side -f "$scratch/crds.yaml"
"${kube[@]}" wait --for=condition=Established --timeout=30s -f "$scratch/crds.yaml"
"${kube[@]}" apply -k "$scratch"
"${kube[@]}" rollout status deployment/argo-rollouts --timeout=60s
