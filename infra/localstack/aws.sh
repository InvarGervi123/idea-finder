#!/usr/bin/env bash
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd -P)
cd "$repo"
# Only fixed local endpoints and the container's dummy credentials are available.
exec docker compose -f compose.yaml -f compose.localstack.yaml exec -T localstack \
  aws --endpoint-url http://127.0.0.1:4566 --region us-east-1 "$@"
