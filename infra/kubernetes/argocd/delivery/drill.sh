#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && $1 == kind-* ]] || { echo "Usage: $0 KIND_CONTEXT" >&2; exit 2; }
context=$1
cd "$(dirname "$0")/../../../.."
delivery=infra/kubernetes/argocd/delivery
kube=(kubectl --context "$context" --request-timeout=15s)
argo=("${kube[@]}" -n argocd)
"${argo[@]}" get statefulset argocd-application-controller >/dev/null
for ns in idea-staging idea-production; do
  [[ -z $("${kube[@]}" get ns "$ns" --ignore-not-found -o name) ]] || {
    echo "Namespace $ns exists. Choose a clean drill cluster." >&2; exit 1;
  }
done
for object in appproject/idea-delivery application/idea-staging application/idea-production \
    pod/idea-gitops-repo service/idea-gitops-repo networkpolicy/idea-gitops-repo; do
  [[ -z $("${argo[@]}" get "$object" --ignore-not-found -o name) ]] || {
    echo "Object $object exists. Choose a clean drill cluster." >&2; exit 1;
  }
done

scratch=$(mktemp -d /tmp/idea-gitops-XXXXXXXX)
umask 077
cleanup() {
  local status=$?
  if (( status )); then
    "${argo[@]}" get applications -o wide >&2 || true
    for ns in idea-staging idea-production; do
      "${kube[@]}" -n "$ns" get pods,jobs >&2 || true
      "${kube[@]}" -n "$ns" logs "job/$ns-release-check" --tail=20 >&2 || true
    done
  fi
  if [[ ${GITOPS_KEEP:-0} == 1 ]] && (( !status )); then
    echo "Retained the two local environments and Git worktree at $scratch"
    return
  fi
  "${argo[@]}" delete application idea-staging idea-production --ignore-not-found --wait=false
  "${argo[@]}" delete -f "$delivery/project.yaml" -f "$delivery/repository.yaml" \
    --ignore-not-found --wait=false
  "${kube[@]}" delete namespace idea-staging idea-production --ignore-not-found --wait=false
  rm -rf -- "$scratch"
}
trap cleanup EXIT
repo=$scratch/release.git
work=$scratch/work
git init --bare --initial-branch=staging "$repo" >/dev/null
git --git-dir="$repo" config gitops.context "$context"
git --git-dir="$repo" config gitops.gate "$PWD/$delivery/gate.py"
cp "$delivery/pre-receive.sh" "$repo/hooks/pre-receive"
git clone "$repo" "$work"
g=(git -C "$work" -c user.name=GitOps-Drill -c user.email=gitops-drill@example.invalid)
mkdir -p "$work/infra/kubernetes"
cp -R infra/kubernetes/chart "$work/infra/kubernetes/"
"${g[@]}" add .
"${g[@]}" commit -qm "Initial local release"
"${argo[@]}" apply -f "$delivery/project.yaml" -f "$delivery/repository.yaml"
"${argo[@]}" wait --for=condition=Ready pod/idea-gitops-repo --timeout=80s
git --git-dir="$repo" config gitops.publisher "$PWD/$delivery/publish.sh"
cp "$delivery/post-receive.sh" "$repo/hooks/post-receive"
"${g[@]}" push origin HEAD:refs/heads/staging

for ns in idea-staging idea-production; do
  "${kube[@]}" create namespace "$ns"
  "${kube[@]}" label namespace "$ns" pod-security.kubernetes.io/enforce=restricted
  python -c 'import secrets; print(secrets.token_urlsafe(32), end="")' > "$scratch/$ns-password"
  "${kube[@]}" -n "$ns" create secret generic idea-finder-grafana-admin \
    --from-file="admin-password=$scratch/$ns-password"
  rm -f -- "$scratch/$ns-password"
done

wait_status() {
  local name=$1 commit=$2 expected=$3 deadline=$((SECONDS + 230))
  while (( SECONDS < deadline )); do
    "${argo[@]}" get application "$name" -o json > "$scratch/$name.json"
    if python - "$commit" "$expected" "$scratch/$name.json" <<'PY'
import json
import sys
from pathlib import Path

commit, expected, path = sys.argv[1:]
status = json.loads(Path(path).read_text()).get("status", {})
operation = status.get("operationState", {})
if expected == "healed":
    success = (
        status.get("sync", {}).get("status") == "Synced"
        and status.get("sync", {}).get("revision") == commit
        and status.get("health", {}).get("status") == "Healthy"
        and operation.get("phase") == "Succeeded"
        and operation.get("operation", {}).get("sync", {}).get("autoHealAttemptsCount", 0) > 0
    )
elif expected == "failed":
    result = operation.get("syncResult", {})
    success = (
        result.get("revision") == commit
        and operation.get("phase") in {"Failed", "Error"}
        and any(
            r.get("hookType") == "PostSync" and r.get("hookPhase") == "Failed"
            for r in result.get("resources", [])
        )
    )
else:
    result = operation.get("syncResult", {})
    success = (
        status.get("sync", {}).get("status") == "Synced"
        and status.get("sync", {}).get("revision") == commit
        and status.get("health", {}).get("status") == "Healthy"
        and operation.get("phase") == "Succeeded"
        and result.get("revision") == commit
        and any(
            r.get("hookType") == "PostSync" and r.get("hookPhase") == "Succeeded"
            for r in result.get("resources", [])
        )
    )
sys.exit(not success)
PY
    then return 0; fi
    sleep 2
  done
  cat "$scratch/$name.json" >&2
  return 1
}
deploy_env() {
  python "$delivery/application.py" "$1" | "${argo[@]}" apply -f -
}
promotion() {
  "$delivery/promote.sh" "$context" "$work" origin
}
commit_release() {
  "${g[@]}" add .
  "${g[@]}" commit -qm "$1"
  "${g[@]}" push origin HEAD:refs/heads/staging >&2
  "${g[@]}" rev-parse HEAD
}
marker() {
  sed -i "s/^  revisionMarker:.*/  revisionMarker: \"$1\"/" \
    "$work/infra/kubernetes/chart/values.yaml"
}
seed() {
  "${kube[@]}" -n "$1" exec "deployment/$1-app" -- idea-finder ingest --provider demo
  "${kube[@]}" -n "$1" exec "deployment/$1-app" -- idea-finder export > "$scratch/$1-export.json"
  "${kube[@]}" -n "$1" get pvc "$1-app" -o jsonpath='{.metadata.uid}' > "$scratch/$1-claim"
}
persistence() {
  "${kube[@]}" -n "$1" exec "deployment/$1-app" -- idea-finder export | cmp "$scratch/$1-export.json"
  "${kube[@]}" -n "$1" get pvc "$1-app" -o jsonpath='{.metadata.uid}' | cmp "$scratch/$1-claim"
}
start=$SECONDS
initial=$("${g[@]}" rev-parse HEAD)
deploy_env staging
wait_status idea-staging "$initial" healthy
printf 'Initial staging deployment and PostSync: %ss\n' "$((SECONDS-start))"
seed idea-staging
infra/tracing/smoke.sh "$context" idea-staging

start=$SECONDS
promotion
deploy_env production
wait_status idea-production "$initial" healthy
printf 'Initial production promotion and PostSync: %ss\n' "$((SECONDS-start))"
seed idea-production
[[ $(cat "$scratch/idea-staging-claim") != "$(cat "$scratch/idea-production-claim")" ]]

for ns in idea-staging idea-production; do
  if "${kube[@]}" -n "$ns" auth can-i get secrets --as="system:serviceaccount:$ns:$ns" --quiet; then
    echo "Workload service account can read secrets" >&2; exit 1
  fi
  "${kube[@]}" -n "$ns" exec "deployment/$ns-grafana" -- sh -c 'test -s /run/credentials/admin-password'
  "${kube[@]}" -n "$ns" exec "deployment/$ns-app" -- python -c '
import os
from urllib.request import urlopen
with urlopen(os.environ["OLLAMA_BASE_URL"] + "/api/tags", timeout=3) as response:
    assert response.status == 200
'
done
"${kube[@]}" -n idea-staging exec deployment/idea-staging-app -- python -c '
import socket
try:
    with socket.create_connection(("idea-production-app.idea-production.svc.cluster.local", 8000), 3):
        raise RuntimeError("Cross-environment access unexpectedly succeeded")
except TimeoutError:
    pass
'
echo "Distinct claims, mounted Grafana secrets, workload RBAC and cross-namespace isolation passed"

start=$SECONDS
"${kube[@]}" -n idea-staging scale deployment idea-staging-app --replicas=0
for ((deadline=SECONDS+60; SECONDS<deadline;)); do
  [[ $("${kube[@]}" -n idea-staging get deployment idea-staging-app \
    -o jsonpath='{.spec.replicas}') == 1 ]] && break
  sleep 1
done
[[ $("${kube[@]}" -n idea-staging get deployment idea-staging-app -o jsonpath='{.spec.replicas}') == 1 ]]
wait_status idea-staging "$initial" healed
printf 'Replica drift was self-healed and staging was healthy: %ss\n' "$((SECONDS-start))"
persistence idea-staging

marker failure-drill
sed -i '/^def main() -> None:/a\    raise RuntimeError("Intentional PostSync failure")' \
  "$work/infra/kubernetes/chart/checks/post-sync.py"
start=$SECONDS
bad=$(commit_release "Introduce a deliberately failing PostSync hook")
wait_status idea-staging "$bad" failed
printf 'Failed staging PostSync detected: %ss\n' "$((SECONDS-start))"
"${kube[@]}" -n idea-staging logs job/idea-staging-release-check | grep -F 'Intentional PostSync failure'
if promotion; then echo "Invalid release reached production" >&2; exit 1; fi
if "${g[@]}" push origin "$bad:refs/heads/production"; then
  echo "Direct push bypassed the production gate" >&2; exit 1
fi
[[ $(git --git-dir="$repo" rev-parse production) == "$initial" ]]
wait_status idea-production "$initial" healthy
persistence idea-production
echo "Failed staging candidate did not move the production Git ref"

"${g[@]}" revert --no-edit "$bad" >/dev/null
recovery=$("${g[@]}" rev-parse HEAD)
start=$SECONDS
"${g[@]}" push origin HEAD:refs/heads/staging
wait_status idea-staging "$recovery" healthy
printf 'Staging recovered after Git revert: %ss\n' "$((SECONDS-start))"
persistence idea-staging

marker revision-two
start=$SECONDS
good=$(commit_release "Roll out a validated release")
wait_status idea-staging "$good" healthy
printf 'Staging synced a healthy release: %ss\n' "$((SECONDS-start))"
start=$SECONDS
promotion
wait_status idea-production "$good" healthy
printf 'Validated production promotion: %ss\n' "$((SECONDS-start))"
persistence idea-production

"${g[@]}" revert --no-edit "$good" >/dev/null
rollback=$("${g[@]}" rev-parse HEAD)
start=$SECONDS
"${g[@]}" push origin HEAD:refs/heads/staging
wait_status idea-staging "$rollback" healthy
promotion
wait_status idea-production "$rollback" healthy
printf 'Git rollback through staging and production: %ss\n' "$((SECONDS-start))"
persistence idea-staging
persistence idea-production
