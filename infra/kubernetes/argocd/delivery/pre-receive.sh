#!/usr/bin/env bash
set -euo pipefail
while read -r old candidate ref; do
  [[ $ref == refs/heads/production ]] || continue
  if [[ $candidate == 0000000000000000000000000000000000000000 ]] ||
      { [[ $old != 0000000000000000000000000000000000000000 ]] &&
        ! git merge-base --is-ancestor "$old" "$candidate"; }; then
    echo "Production only accepts validated fast-forward releases." >&2
    exit 1
  fi
  if [[ $(git rev-parse --verify refs/heads/staging) != "$candidate" ]]; then
    echo "Production must match the current staging Git ref." >&2
    exit 1
  fi
  context=$(git config --local gitops.context)
  gate=$(git config --local gitops.gate)
  kubectl --context "$context" --request-timeout=10s -n argocd get application idea-staging -o json |
    python "$gate" "$candidate"
done
