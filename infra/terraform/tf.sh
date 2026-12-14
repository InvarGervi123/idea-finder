#!/usr/bin/env bash
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/../.." && pwd -P)
scope=${1:?Use platform, development, staging or localstack}
operation=${2:?Use init, validate, plan, apply, output or destroy}
shift 2
case "$scope" in
  platform|localstack) root=$scope ;;
  development|staging) root=environment ;;
  *) exit 2 ;;
esac

state_root=${IDEA_TF_STATE_DIR:?Set IDEA_TF_STATE_DIR outside the checkout}
[[ "$state_root" == /* ]] || { echo "Use an absolute state path." >&2; exit 2; }
state_root=$(realpath -m "$state_root")
[[ "$state_root/" != "$repo/"* ]] || { echo "State must be outside the checkout." >&2; exit 2; }
state_dir="$state_root/$scope"
mkdir -p "$state_root" "$state_dir"
for directory in "$state_root" "$state_dir"; do
  [[ ! -L "$directory" && -O "$directory" && $(stat -c %a "$directory") == 700 ]] || {
    echo "State directories must be private (0700) and owned by the operator." >&2
    exit 2
  }
done
export TF_DATA_DIR="$state_dir/providers"
export TF_IN_AUTOMATION=1
export CHECKPOINT_DISABLE=1
tf=(terraform "-chdir=$repo/infra/terraform/$root")
state="$state_dir/terraform.tfstate"
for path in "$TF_DATA_DIR" "$state" "$state_dir/cluster-uid"; do
  [[ ! -L "$path" ]] || { echo "State paths may not be symlinks." >&2; exit 2; }
done
if [[ "$scope" == localstack ]]; then
  while IFS= read -r name; do
    case "$name" in
      TF_CLI_ARGS*) unset "$name" ;;
    esac
  done < <(compgen -e)
fi
case "$operation" in
  init)
    [[ $# == 0 ]]
    exec "${tf[@]}" init -input=false -lockfile=readonly "-backend-config=path=$state"
    ;;
  validate)
    [[ $# == 0 ]]
    exec "${tf[@]}" validate
    ;;
  output)
    exec "${tf[@]}" output "$@"
    ;;
  plan|apply|destroy) ;;
  *) exit 2 ;;
esac

if [[ "$scope" == localstack ]]; then
  for option in "$@"; do
    case "$operation:$option" in
      plan:-detailed-exitcode|apply:-auto-approve|destroy:-auto-approve) ;;
      *) echo "Unsupported argument: $option" >&2; exit 2 ;;
    esac
  done
  # Keep inherited AWS settings, proxies and Terraform argument injection out of API calls.
  while IFS= read -r name; do
    case "$name" in
      AWS_*|HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|http_proxy|https_proxy|all_proxy)
        unset "$name"
        ;;
    esac
  done < <(compgen -e)
  export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
  export AWS_EC2_METADATA_DISABLED=true NO_PROXY=127.0.0.1 no_proxy=127.0.0.1
  port=${IDEA_LOCALSTACK_PORT:-4566}
  input=true
  if [[ "$operation" == plan || $# != 0 ]]; then input=false; fi
  exec "${tf[@]}" "$operation" "-input=$input" -lock-timeout=45s "$@" "-var=port=$port"
fi

kubeconfig=${IDEA_TF_KUBECONFIG:?Set IDEA_TF_KUBECONFIG}
context=${IDEA_TF_CONTEXT:?Set IDEA_TF_CONTEXT}
expected_uid=${IDEA_TF_CLUSTER_UID:?Set IDEA_TF_CLUSTER_UID}
[[ "$kubeconfig" == /* && "$expected_uid" =~ ^[0-9a-f-]{36}$ ]]
live_uid=$(kubectl --kubeconfig "$kubeconfig" --context "$context" --request-timeout=15s \
  get namespace kube-system -o 'jsonpath={.metadata.uid}')
[[ "$live_uid" == "$expected_uid" ]] || { echo "Kubernetes cluster UID mismatch." >&2; exit 1; }

if [[ -e "$state" && ! -e "$state_dir/cluster-uid" ]]; then
  echo "The local state has no cluster binding." >&2
  exit 1
fi
if [[ "$operation" != plan && ! -e "$state_dir/cluster-uid" ]]; then
  [[ "$operation" == apply && ! -e "$state" ]] || {
    echo "An apply must bind this state directory to its cluster first." >&2
    exit 1
  }
  # Create the binding exclusively. Concurrent inits may select only one cluster.
  (set -o noclobber; printf '%s\n' "$expected_uid" > "$state_dir/cluster-uid") || true
fi
if [[ -e "$state_dir/cluster-uid" && $(<"$state_dir/cluster-uid") != "$expected_uid" ]]; then
  echo "This state directory belongs to a different Kubernetes cluster." >&2
  exit 1
fi

# Keep execution on this backend and identity. Saved plans and targeting may bypass the guard.
for option in "$@"; do
  case "$operation:$option" in
    plan:-detailed-exitcode|apply:-auto-approve|destroy:-auto-approve) ;;
    *) echo "Unsupported argument: $option" >&2; exit 2 ;;
  esac
done
args=()
if [[ "$scope" != platform ]]; then
  config=${IDEA_TF_CONFIG_DIR:?Set IDEA_TF_CONFIG_DIR with per-environment tfvars}
  [[ "$config" == /* && -r "$config/$scope.tfvars" ]]
  args+=("-var-file=$config/$scope.tfvars" "-var=environment=$scope")
fi
input=true
if [[ "$operation" == plan || $# != 0 ]]; then input=false; fi
exec "${tf[@]}" "$operation" "-input=$input" -lock-timeout=45s "$@" "${args[@]}" \
  "-var=kubeconfig=$kubeconfig" "-var=context=$context" "-var=cluster_uid=$expected_uid"
