#!/usr/bin/env bash
set -euo pipefail
[[ $# == 3 ]] || { echo "Usage: $0 KIND_CONTEXT WORKTREE GIT_REMOTE" >&2; exit 2; }
context=$1
[[ $context == kind-* ]] || { echo "Use an explicit Kind context." >&2; exit 2; }
[[ $3 != -* ]] || exit 2
verify="$(dirname "$0")/gate.py"
git_command=(git -C "$2")
timeout 30 "${git_command[@]}" fetch --no-tags "$3" refs/heads/staging
candidate=$("${git_command[@]}" rev-parse 'FETCH_HEAD^{commit}')
kubectl --context "$context" --request-timeout=10s -n argocd get application idea-staging -o json |
  python "$verify" "$candidate"
timeout 30 "${git_command[@]}" push "$3" "$candidate:refs/heads/production"
