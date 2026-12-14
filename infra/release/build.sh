#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 ]] || { echo "Usage: $0 PLANNED_OUTPUT_DIRECTORY" >&2; exit 2; }
output=$(realpath "$1")
[[ $(uname -m) == x86_64 ]] || { echo "Release builds require amd64" >&2; exit 2; }
read -r version commit < <(python -c '
import json, sys
from pathlib import Path
plan = json.loads(Path(sys.argv[1], "plan.json").read_text())
print(plan["version"], plan["commit"])
' "$output")
[[ $commit == "$(git rev-parse HEAD)" ]]
source_dir=$(mktemp -d)
container=
cleanup() {
  if [[ -n $container ]]; then docker rm -f "$container" >/dev/null; fi
  rm -rf "$source_dir"
}
trap cleanup EXIT
git archive "$commit" | tar -x -C "$source_dir"
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(git show -s --format=%ct "$commit")
sed -i -E "s/^version = \"[0-9]+\.[0-9]+\.[0-9]+\"$/version = \"$version\"/" \
  "$source_dir/pyproject.toml"
# Build from a committed snapshot and keep packaging outputs outside the image context.
image="idea-finder:$version"
BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker build --platform linux/amd64 --label "org.opencontainers.image.version=$version" \
  --label "org.opencontainers.image.revision=$commit" \
  --label "org.opencontainers.image.source=https://github.com/OpenTechIL/idea-finder" \
  --tag "$image" "$source_dir" >&2
python -m build --outdir "$output" "$source_dir" >&2
version_command='from importlib.metadata import version; print(version("municipal-idea-finder"))'
[[ $(docker run --rm --network none --entrypoint python "$image" -c "$version_command") == "$version" ]]
container=$(docker run -d --network none "$image")
for attempt in {1..20}; do
  if docker exec "$container" python -m idea_finder.operations probe >/dev/null 2>&1; then
    break
  fi
  if [[ $attempt == 20 ]]; then docker logs "$container" >&2; exit 1; fi
  sleep 1
done

archive="$output/idea-finder-$version.tar.gz"
docker save "$image" | gzip -n > "$archive"
docker run --rm --network none --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$output,dst=/release" \
  aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 \
  image --cache-dir /tmp/trivy --input "/release/${archive##*/}" --format cyclonedx \
  --output /release/sbom.cdx.json >&2
docker image inspect "$image" --format '{{.Id}}'
