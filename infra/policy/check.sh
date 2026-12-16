#!/usr/bin/env bash
set -euo pipefail
cd -P "$(dirname "$0")/../.."

policy=infra/policy
work=$(mktemp -d /tmp/idea-policy.XXXXXXXX)
trap 'rm -rf "$work"' EXIT

mkdir "$work/rendered"
python3 - "$PWD" "$work/rendered" > "$work/context.json" <<'PYTHON'
import json
import sys

json.dump({"policy_run": {"root": sys.argv[1], "rendered": sys.argv[2]}}, sys.stdout)
PYTHON
conftest verify --policy "$policy/rego" --data "$policy/data"
helm template idea infra/kubernetes/chart > "$work/rendered/default.yaml"
for values in infra/kubernetes/profiles/*.yaml infra/kubernetes/chart/values-delivery.yaml; do
  helm template idea infra/kubernetes/chart -f "$values" > "$work/rendered/${values##*/}"
done
helm template idea infra/kubernetes/chart -f infra/kubernetes/chart/values-delivery.yaml \
  --set-string "app.image=ghcr.io/opentechil/idea-finder:0.1.0@sha256:$(printf '%064d' 0)" \
  > "$work/rendered/release-image.yaml"

kubectl kustomize --enable-helm infra/kubernetes > "$work/rendered/kustomize.yaml"
kubectl kustomize --enable-helm --load-restrictor LoadRestrictionsNone infra/kubernetes/kafka > "$work/rendered/kustomize-kafka.yaml"
kubectl kustomize --enable-helm infra/kubernetes/vault > "$work/rendered/kustomize-vault.yaml"
kubectl kustomize --enable-helm infra/kubernetes/autoscaling > "$work/rendered/kustomize-autoscaling.yaml"
kubectl kustomize --enable-helm infra/kubernetes/logging > "$work/rendered/kustomize-logging.yaml"
kubectl kustomize --enable-helm infra/kubernetes/mesh > "$work/rendered/kustomize-mesh.yaml"
kubectl kustomize --enable-helm infra/kubernetes/gateway > "$work/rendered/kustomize-gateway.yaml"
kubectl kustomize --enable-helm infra/kubernetes/progressive-delivery > "$work/rendered/kustomize-progressive-delivery.yaml"
kubectl kustomize --enable-helm infra/kubernetes/admission > "$work/rendered/kustomize-admission.yaml"
kubectl kustomize --enable-helm infra/kubernetes/cost-monitoring > "$work/rendered/kustomize-cost-monitoring.yaml"
helm template idea infra/kubernetes/chart -n idea-finder -f infra/kubernetes/autoscaling/values.yaml \
  -f infra/kubernetes/mesh/values.yaml -f infra/kubernetes/vault/values.yaml \
  --set delivery.postSync=true \
  --set-string 'vault.mappings.kafka-worker.IDEA_FINDER_PG_PASSWORD=idea-secrets/postgresql#value' \
  > "$work/rendered/mesh-combined.yaml"
helm template idea infra/kubernetes/chart -f infra/kubernetes/vault/values.yaml \
  --set kafka.enabled=true --set kafka.producer.enabled=true \
  --set-string 'vault.mappings.kafka-worker.IDEA_FINDER_PG_PASSWORD=idea-secrets/postgresql#value' \
  --set-string 'vault.mappings.kafka-producer.NYC_OPEN_DATA_APP_TOKEN=idea-secrets/nyc#value' \
  > "$work/rendered/vault-kafka.yaml"
kubectl kustomize infra/kubernetes/chart/files/tracing > "$work/rendered/kustomize-tracing.yaml"

if [[ -n ${1:-} ]]; then
  printf '%s  %s\n' 8c0eecd5e6f719a9378e903ee1d9bc54faf95ecba6c78985a61bba0a1f5e5729 "$1" | sha256sum -c -
  helm template keda "$1" --namespace keda -f infra/kubernetes/autoscaling/keda-values.yaml \
    > "$work/rendered/keda-platform.yaml"
fi

conftest test --policy "$policy/rego" --data "$policy/data" --data "$work/context.json" \
  "$work/rendered"/*.yaml "$policy/fixtures/admission-compliant.yaml" \
  infra/kubernetes/argocd/*.yaml infra/kubernetes/argocd/delivery/*.yaml

# Track only checked-in Terraform source. Provider caches and local state are excluded.
mapfile -d '' -t terraform_files < <(git ls-files -z -- '*.tf' '*.tf.json')
if (( ${#terraform_files[@]} == 0 )); then
  echo "No tracked Terraform source found" >&2
  exit 1
fi
conftest test --policy "$policy/rego" --data "$policy/data" --data "$work/context.json" "${terraform_files[@]}"

# Treat parse/compile errors differently from a policy denial.
for parser in yaml hcl2; do
  case "$parser" in
    yaml)
      fixture="$policy/fixtures/insecure.yaml"
      expected=(K8S_PRIVILEGED K8S_ESCALATION K8S_ROOT_FILESYSTEM K8S_CAPABILITIES
        K8S_NON_ROOT K8S_SECCOMP K8S_POD_ISOLATION K8S_HOST_PATH K8S_RESOURCES K8S_IMAGE_SOURCE)
      ;;
    hcl2)
      fixture="$policy/fixtures/insecure.hcl"
      expected=(TF_PUBLIC_INGRESS TF_S3_PUBLIC TF_SQS_ENCRYPTION
        TF_DATABASE_PUBLIC TF_DATABASE_ENCRYPTION TF_HELM_SOURCE)
      ;;
  esac
  status=0
  conftest test --parser "$parser" --policy "$policy/rego" --data "$policy/data" --data "$work/context.json" \
    --no-color "$fixture" > "$work/rejected.txt" 2>&1 || status=$?
  cat "$work/rejected.txt"
  [[ "$status" == 1 ]] || exit 1
  for rule in "${expected[@]}"; do
    if ! grep -q "FAIL - .* $rule " "$work/rejected.txt"; then
      echo "Expected $rule to reject $fixture" >&2
      exit 1
    fi
  done
done
