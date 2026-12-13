#!/usr/bin/env bash
set -euo pipefail
# Drain ref updates before starting a repository-wide snapshot.
cat >/dev/null
context=$(git config --local gitops.context)
publisher=$(git config --local gitops.publisher)
if ! "$publisher" "$context" "$(git rev-parse --absolute-git-dir)"; then
  echo "Push recorded, but GitOps publication failed. Retry with publish.sh." >&2
  exit 1
fi
