#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

check_compose_security() {
  docker compose --env-file .env.example -f compose.yaml -f compose.tracing.yaml "$@" \
    --profile monitoring --profile ops config --format json |
    python -c '
import json
import sys

services = json.load(sys.stdin)["services"]
for name, service in services.items():
    if (
        service.get("privileged")
        or service.get("network_mode") == "host"
        or service.get("pid") == "host"
        or service.get("cap_add")
        or "ALL" not in service.get("cap_drop", [])
        or "no-new-privileges:true" not in service.get("security_opt", [])
    ):
        sys.exit(f"{name} violates the Compose privilege boundary")
    ports = service.get("ports", [])
    if name == "idea-alloy" and any(
        port.get("target") != 1514 or port.get("protocol") != "udp" for port in ports
    ):
        sys.exit("Alloy may only receive syslog on its loopback UDP listener")
    if (name not in {"app", "grafana", "idea-jaeger", "idea-alloy"} and ports) or any(
        port.get("host_ip") != "127.0.0.1" for port in ports
    ):
        sys.exit(f"{name} violates the Compose port exposure policy")
    for mount in service.get("volumes", []):
        if mount["type"] == "bind" and (
            not mount.get("read_only")
            or mount["source"].endswith("/docker.sock")
            or mount["target"].endswith("/docker.sock")
        ):
            sys.exit(f"{name} has an unsafe Compose bind mount")
logging_services = {"idea-loki", "idea-alloy"} & services.keys()
for name in {"app", "backup", "ollama", "prometheus", "idea-otel-collector", "idea-jaeger"} | logging_services:
    if not services[name].get("read_only"):
        sys.exit(f"{name} must have a read-only root filesystem")
for name in {"ollama", "prometheus", "grafana", "idea-otel-collector", "idea-jaeger"} | logging_services:
    if "@sha256:" not in services[name]["image"]:
        sys.exit(f"{name} must use a digest-pinned image in the default Compose configuration")
for name in ("app", "backup", "ollama"):
    mounts = services[name]["tmpfs"]
    if len(mounts) != 1 or not mounts[0].startswith("/tmp:"):
        sys.exit(f"{name} must have one /tmp mount with its options in a single entry")
'
}
check_compose_security
check_compose_security -f compose.logging.yaml
docker compose --env-file .env.example -f compose.yaml -f compose.secrets.yaml \
  --profile monitoring --profile ops config --quiet
python -m json.tool infra/grafana/dashboards/idea-finder.json >/dev/null
ansible-playbook -i infra/ansible/inventory.example.ini infra/ansible/deploy.yml \
  -e idea_finder_vault_file=vault.example.yml --syntax-check
bash -n infra/smoke.sh
bash -n infra/security/scan-secrets.sh
bash -n infra/disaster-recovery/recover.sh
bash -n infra/disaster-recovery/drill.sh
bash -n infra/resource-optimization/ollama-check.sh
docker compose --env-file .env.example -f compose.yaml -f compose.minimal.yaml config --quiet
bash -n infra/tracing/smoke.sh
docker compose --env-file .env.example -f compose.yaml -f compose.postgresql.yaml \
  -f compose.tracing.yaml --profile pg-ops config --quiet
bash -n infra/postgresql/check-compose.sh
bash -n infra/postgresql/check-kubernetes.sh
sh -n infra/kubernetes/chart/files/postgresql/10-idea-finder.sh
sh -n infra/kubernetes/chart/files/postgresql/archive.sh
docker compose --env-file .env.example -f compose.yaml -f compose.postgresql.yaml \
  -f compose.kafka.yaml -f compose.tracing.yaml --profile kafka-ops --profile monitoring config --quiet
bash -n infra/kafka/check-compose.sh
sh -n infra/kubernetes/chart/files/kafka/broker.sh
bash -n infra/logging/smoke.sh
docker compose --env-file .env.example -f compose.yaml -f compose.postgresql.yaml \
  -f compose.kafka.yaml -f compose.tracing.yaml -f compose.logging.yaml \
  -f compose.logging-postgresql.yaml -f compose.logging-kafka.yaml \
  --profile kafka-ops --profile monitoring config --quiet
