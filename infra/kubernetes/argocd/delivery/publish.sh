#!/usr/bin/env bash
set -euo pipefail
[[ $# == 2 && $1 == kind-* ]] || { echo "Usage: $0 KIND_CONTEXT BARE_GIT_DIRECTORY" >&2; exit 2; }
exec 9>"$2/idea-publication.lock"
flock -w 20 9
tar -C "$2" --exclude=idea-publication.lock -cf - . |
  kubectl --context "$1" --request-timeout=20s -n argocd exec -i idea-gitops-repo -- sh -ec '
    point=$(mktemp -d /git/revision.XXXXXXXX)
    tar -xf - -C "$point"
    ln -sfn "$point" /git/www/next
    mv -Tf /git/www/next /git/www/release.git
  '
# Notify the two existing Applications only after the Git snapshot is visible.
# A hard refresh invalidates Argo's cached branch tip without requesting a sync.
argo=(kubectl --context "$1" --request-timeout=10s -n argocd)
applications=$("${argo[@]}" get application idea-staging idea-production --ignore-not-found -o name)
if [[ -n $applications ]]; then
  while IFS= read -r app; do
    "${argo[@]}" annotate "$app" argocd.argoproj.io/refresh=hard --overwrite
  done <<< "$applications"
fi
