#!/usr/bin/env bash
set -euo pipefail
version=${TAG#v}
candidate="$REGISTRY_IMAGE:candidate-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
release_image="$REGISTRY_IMAGE:$TAG"
issuer=https://token.actions.githubusercontent.com
verification=(--certificate-identity "$SIGNER" --certificate-oidc-issuer "$issuer")

printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
trap 'docker logout ghcr.io >/dev/null' EXIT
# Only a missing manifest permits publication. Authentication and registry errors stop it.
if lookup=$(docker buildx imagetools inspect "$release_image" 2>&1); then
  echo "Versioned registry image already exists" >&2
  exit 1
fi
if ! grep -qiE 'manifest unknown|: not found$' <<<"$lookup"; then
  echo "$lookup" >&2
  exit 1
fi
docker tag "idea-finder:$version" "$candidate"
push_log=$(docker push "$candidate")
printf '%s\n' "$push_log"
digest=$(awk '$2 == "digest:" && $4 == "size:" {print $3}' <<<"$push_log")
[[ $digest =~ ^sha256:[0-9a-f]{64}$ ]]
image="$REGISTRY_IMAGE@$digest"
config_digest=$(docker buildx imagetools inspect "$image" --raw | jq -er '.config.digest')
[[ $config_digest == "$(docker image inspect "idea-finder:$version" --format '{{.Id}}')" ]]
cosign sign --yes "$image"
cosign verify "${verification[@]}" "$image" >/dev/null
python infra/release/release.py attest "$RELEASE_DIR" "$image" \
  "$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
python infra/release/release.py validate "$RELEASE_DIR"
bundle="$RELEASE_DIR/provenance.sigstore.json"
cosign sign-blob --yes --bundle "$bundle" "$RELEASE_DIR/provenance.json"
cosign verify-blob "${verification[@]}" --bundle "$bundle" "$RELEASE_DIR/provenance.json"
gh release create "$TAG" "$RELEASE_DIR"/* --verify-tag --draft \
  --title "$TAG" --notes-file "$RELEASE_DIR/release-notes.md"
docker buildx imagetools create --prefer-index=false --tag "$release_image" "$image"
published_digest=$(docker buildx imagetools inspect "$release_image" --format '{{json .Manifest}}' | jq -er '.digest')
[[ $published_digest == "$digest" ]]
gh release edit "$TAG" --draft=false
