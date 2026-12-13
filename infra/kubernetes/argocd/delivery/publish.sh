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
