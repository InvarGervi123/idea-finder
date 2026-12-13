#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && $1 == kind-* ]] || { echo "Usage: $0 KIND_CONTEXT" >&2; exit 2; }
kube=(kubectl --context "$1" --request-timeout=30s)
if [[ -n $("${kube[@]}" get namespace argocd --ignore-not-found -o name) ||
      -n $("${kube[@]}" get crd applications.argoproj.io --ignore-not-found -o name) ]]; then
  echo "An Argo CD installation already exists. Reuse it after checking its configuration." >&2
  exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
curl -fsSL --max-time 45   https://raw.githubusercontent.com/argoproj/argo-cd/v3.2.0/manifests/install.yaml   -o "$scratch/install.yaml"
printf '%s  %s\n' 51299a0ff760849a4b92bb6c0044875bc17f0725c0a475203cd555457b2e38a4 \
  "$scratch/install.yaml" | sha256sum -c -
"${kube[@]}" create namespace argocd
"${kube[@]}" -n argocd apply --server-side -f "$scratch/install.yaml"
"${kube[@]}" -n argocd patch configmap argocd-cm --type merge -p \
  '{"data":{"timeout.reconciliation":"15s","timeout.reconciliation.jitter":"0s"}}'
"${kube[@]}" -n argocd rollout restart statefulset/argocd-application-controller
kubectl --context "$1" -n argocd rollout status statefulset/argocd-application-controller --timeout=180s
kubectl --context "$1" -n argocd rollout status deployment/argocd-repo-server --timeout=180s
