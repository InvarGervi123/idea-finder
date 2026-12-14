#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
scratch=$(mktemp -d)
cluster="idea-tf-${scratch##*.}"
cluster=${cluster,,}
export IDEA_TF_KUBECONFIG="$scratch/kind.kubeconfig"
export IDEA_TF_CONTEXT="kind-$cluster"
export IDEA_TF_STATE_DIR="$scratch/state"
export IDEA_TF_CONFIG_DIR="$scratch/config"
export TF_PLUGIN_CACHE_DIR=${TF_PLUGIN_CACHE_DIR:-"$scratch/provider-cache"}
export KUBECONFIG="$IDEA_TF_KUBECONFIG"
app_image=${IDEA_FINDER_IMAGE:-idea-finder:local}
revision=8aa3a9bbee495c44e988a2c38861b249716bf873
node_image=${IDEA_TF_NODE_IMAGE:-kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f}
[[ "$node_image" =~ @sha256:[a-f0-9]{64}$ ]]
tf=infra/terraform/tf.sh
kube=(kubectl --kubeconfig "$IDEA_TF_KUBECONFIG" --context "$IDEA_TF_CONTEXT")
node_id=
cleanup() {
  local result=$?
  if (( result )); then
    for log in "$scratch"/plan-*.log; do
      [[ ! -f "$log" ]] || tail -28 "$log" >&2
    done
    "${kube[@]}" --request-timeout=10s -n argocd get application,pod -o wide >&2 || true
    "${kube[@]}" --request-timeout=10s get namespaces >&2 || true
  fi
  if [[ -n "$node_id" && $(docker inspect --format '{{.Id}}' "$cluster-control-plane" 2>/dev/null) == "$node_id" ]]; then
    timeout 90 kind delete cluster --name "$cluster" --kubeconfig "$IDEA_TF_KUBECONFIG"
  fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT

mkdir -p "$IDEA_TF_STATE_DIR" "$IDEA_TF_CONFIG_DIR" "$TF_PLUGIN_CACHE_DIR"
existing=$(timeout 20 kind get clusters)
if grep -Fxq "$cluster" <<< "$existing"; then
  echo "A cluster with the generated name already exists." >&2
  exit 1
fi
timeout 180 kind create cluster --name "$cluster" --image "$node_image" \
  --wait 120s --kubeconfig "$IDEA_TF_KUBECONFIG"
node_id=$(docker inspect --format '{{.Id}}' "$cluster-control-plane")
export IDEA_TF_CLUSTER_UID
IDEA_TF_CLUSTER_UID=$("${kube[@]}" --request-timeout=15s get namespace kube-system -o jsonpath='{.metadata.uid}')
images=("$app_image")
for image in quay.io/argoproj/argocd:v3.2.0 ecr-public.aws.com/docker/library/redis:8.2.2-alpine; do
  if docker image inspect "$image" >/dev/null 2>&1; then images+=("$image"); fi
done
docker image save "${images[@]}" | timeout 90 docker exec -i "$node_id" \
  ctr -n k8s.io images import --platform linux/amd64 - >/dev/null

for scope in development staging; do
  automated=false
  if [[ "$scope" == development ]]; then automated=true; fi
  cat > "$IDEA_TF_CONFIG_DIR/$scope.tfvars" <<VARS
revision        = "$revision"
app_image       = "$app_image"
local_app_image = true
automated_sync  = $automated
VARS
done

plan() {
  local scope=$1 expected=$2 label=$3 actual=0
  "$tf" "$scope" plan -detailed-exitcode > "$scratch/plan-$scope-$label.log" 2>&1 || actual=$?
  if [[ "$actual" != "$expected" ]]; then
    echo "Expected Terraform $scope plan status $expected, got $actual ($label)." >&2
    return 1
  fi
  printf '%s plan %s: exit %s\n' "$scope" "$label" "$actual"
}
apply() {
  "$tf" "$1" apply -auto-approve > "$scratch/plan-$1-apply.log" 2>&1
  grep -F 'Apply complete!' "$scratch/plan-$1-apply.log"
}
destroy() {
  "$tf" "$1" destroy -auto-approve > "$scratch/plan-$1-destroy.log" 2>&1
  grep -F 'Destroy complete!' "$scratch/plan-$1-destroy.log"
}
namespace_uid() {
  "${kube[@]}" --request-timeout=15s get namespace "$1" -o jsonpath='{.metadata.uid}'
}
verify_sync() {
  local name="idea-$1"
  "${kube[@]}" -n argocd wait "application/$name" \
    --for=jsonpath='{.status.operationState.phase}'=Succeeded --timeout=150s
  "${kube[@]}" --request-timeout=15s -n argocd get application "$name" -o json |
    python -c '
import json, sys
application = json.load(sys.stdin)
status = application["status"]
assert status["sync"]["revision"] == sys.argv[1] and status["sync"]["status"] == "Synced"
assert status["health"]["status"] == "Healthy"
assert any(row.get("hookType") == "PostSync" and row.get("hookPhase") == "Succeeded"
           for row in status["operationState"]["syncResult"]["resources"])
' "$revision"
}

terraform fmt -check -recursive infra/terraform
for scope in platform development staging; do
  "$tf" "$scope" init
  "$tf" "$scope" validate
  plan "$scope" 2 initial
  apply "$scope"
  plan "$scope" 0 idempotent
done

# Reject accidental reuse of one state's identity with another cluster.
if IDEA_TF_CLUSTER_UID=00000000-0000-0000-0000-000000000000 "$tf" development plan \
    > "$scratch/plan-development-wrong-target.log" 2>&1; then
  echo "Accepted an invalid cluster UID." >&2
  exit 1
fi
grep -q 'cluster UID mismatch' "$scratch/plan-development-wrong-target.log"
verify_sync development
[[ -z $("${kube[@]}" --request-timeout=15s -n idea-staging   get deployment idea-staging-app --ignore-not-found -o name) ]]
"${kube[@]}" --request-timeout=15s -n argocd patch application idea-staging --type=merge \
  -p '{"operation":{"sync":{}}}' >/dev/null
verify_sync staging
"${kube[@]}" --request-timeout=15s -n argocd get appproject idea-development idea-staging -o json |
  python -c '
import json, sys
for item in json.load(sys.stdin)["items"]:
    name = item["metadata"]["name"]
    spec = item["spec"]
    assert spec["sourceRepos"] == ["https://github.com/OpenTechIL/idea-finder.git"]
    assert spec["destinations"] == [{"namespace": name, "server": "https://kubernetes.default.svc"}]
    assert not spec.get("clusterResourceWhitelist")
    assert all(row["kind"] != "Secret" for row in spec["namespaceResourceWhitelist"])
'

# The platform owns namespace policy but leaves workload reconciliation to Argo CD.
"${kube[@]}" --request-timeout=15s label ns idea-development idea-finder.io/environment=drifted --overwrite
plan development 2 drift
grep -q 'drifted' "$scratch/plan-development-drift.log"
plan staging 0 isolated
apply development
plan development 0 repaired

dev_uid=$(namespace_uid idea-development)
stage_uid=$(namespace_uid idea-staging)
argo_uid=$(namespace_uid argocd)
destroy development
[[ -z $("${kube[@]}" --request-timeout=15s get ns idea-development --ignore-not-found -o name) ]]
[[ $(namespace_uid idea-staging) == "$stage_uid" ]]
destroy staging
destroy platform
[[ -z $("${kube[@]}" --request-timeout=15s get ns argocd --ignore-not-found -o name) ]]

plan platform 2 recreate
apply platform
plan development 2 recreate
apply development
[[ $(namespace_uid argocd) != "$argo_uid" && $(namespace_uid idea-development) != "$dev_uid" ]]
verify_sync development
plan platform 0 recreated
plan development 0 recreated
destroy development
destroy platform
echo "Terraform apply, idempotency, drift repair, environment isolation, destroy and recreation passed"
