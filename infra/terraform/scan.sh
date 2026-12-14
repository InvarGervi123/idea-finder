#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
image=aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36

if [[ $(trivy --version 2>/dev/null | head -n 1) == "Version: 0.77.0" ]]; then
  scanner=(trivy)
  root=.
  cache=$(mktemp -d)
  trap 'rm -rf -- "$cache"' EXIT
else
  scanner=(docker run --rm --network none --mount "type=bind,src=$PWD,dst=/checkout,readonly" "$image")
  root=/checkout
  cache=/tmp/trivy-cache
fi
timeout 90 "${scanner[@]}" config --cache-dir "$cache" \
  --skip-check-update --disable-telemetry --exit-code 1 --severity HIGH,CRITICAL \
  --misconfig-scanners terraform,helm,kubernetes \
  --helm-values "$root/infra/terraform/examples/scan-values.yaml" "$root/infra/terraform"
