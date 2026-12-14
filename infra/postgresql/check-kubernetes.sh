#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
context=${1:?Pass a disposable Kind kubeconfig context}
[[ "$context" == kind-* ]]
scratch=$(mktemp -d)
name="idea-pg-${scratch##*.}"
name=${name,,}
chart=infra/kubernetes/chart
app_image=${IDEA_FINDER_IMAGE:-idea-finder:local}
kafka=${IDEA_KAFKA_CHECK:-false}
profile=infra/kubernetes/profiles/postgresql.yaml
overlay=infra/kubernetes
if [[ "$kafka" == true ]]; then
  profile=infra/kubernetes/profiles/kafka.yaml
  overlay=infra/kubernetes/kafka
fi
kube=(kubectl --context "$context" --request-timeout=20s)
app=("${kube[@]}" -n "$name")
argo=("${kube[@]}" -n argocd)
cleanup() {
  local status=$?
  if (( status )); then
    "${argo[@]}" get application "$name" -o yaml >&2 || true
    "${app[@]}" get pods,pvc,jobs >&2 || true
    "${app[@]}" logs statefulset/"$name-postgresql" --tail=30 >&2 || true
    "${app[@]}" logs deployment/"$name-app" --tail=30 >&2 || true
    "${app[@]}" logs job/"$name-release-check" --tail=25 >&2 || true
  fi
  "${argo[@]}" delete application,appproject,pod,service,networkpolicy "$name" \
    --ignore-not-found --wait=false >/dev/null || true
  "${kube[@]}" delete namespace "$name" --ignore-not-found --wait=false >/dev/null || true
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"${kube[@]}" create namespace "$name"
"${kube[@]}" label namespace "$name" pod-security.kubernetes.io/enforce=restricted
umask 077
for file in admin app grafana; do
  python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$scratch/$file"
done
"${app[@]}" create secret generic idea-finder-postgresql \
  --from-file="admin-password=$scratch/admin" --from-file="app-password=$scratch/app"
"${app[@]}" create secret generic idea-finder-grafana-admin --from-file="admin-password=$scratch/grafana"

helm lint "$chart" --strict -f "$profile"
kubectl kustomize "$overlay" --enable-helm --load-restrictor LoadRestrictionsNone > "$scratch/kustomize.yaml"
"${app[@]}" apply --dry-run=server --validate=strict -f "$scratch/kustomize.yaml" >/dev/null

# Publish a Git snapshot over the existing drill's in-cluster Git fixture.
work=$scratch/work
mkdir -p "$work/infra/kubernetes"
cp -R "$chart" "$work/$chart"
git -C "$work" init -q --initial-branch=fixture
git -C "$work" add .
git -C "$work" -c user.name=PostgreSQL-Drill -c user.email=drill@example.invalid commit -qm 'PostgreSQL deployment fixture'
revision=$(git -C "$work" rev-parse HEAD)
git clone --bare --quiet "$work" "$scratch/release.git"
sed "s/idea-gitops-repo/$name/g" infra/kubernetes/argocd/delivery/repository.yaml | "${argo[@]}" create -f -
"${argo[@]}" wait "pod/$name" --for=condition=Ready --timeout=80s
tar -C "$scratch" -cf - release.git | "${argo[@]}" exec -i "$name" -- tar -xf - -C /git/www
repo="git://$name.argocd.svc.cluster.local/release.git"
sed -e "s/name: idea-finder$/name: $name/" -e "s/namespace: idea-finder$/namespace: $name/" \
    -e "s|https://github.com/OpenTechIL/idea-finder.git|$repo|" \
    infra/kubernetes/argocd/project.yaml | "${argo[@]}" create -f -
"${argo[@]}" create -f - <<YAML
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: $name
spec:
  project: $name
  source:
    repoURL: $repo
    path: $chart
    targetRevision: $revision
    helm:
      valuesObject:
        app:
          image: $app_image
          imagePullPolicy: Never
        postgresql:
          enabled: true
        tracing:
          enabled: true
          sampleRatio: "1"
        kafka:
          enabled: $kafka
          worker:
            provider: demo
          producer:
            enabled: $kafka
        ollama:
          enabled: false
        delivery:
          postSync: true
  destination:
    server: https://kubernetes.default.svc
    namespace: $name
  syncPolicy:
    automated: {}
YAML
# Wait on the live object by watch, with explicit deadlines for each phase.
kubectl --context "$context" -n argocd wait "application/$name" \
  --for=jsonpath='{.status.operationState.phase}'=Succeeded --timeout=200s
"${argo[@]}" get application "$name" -o json | python -c '
import json,sys
state=json.load(sys.stdin)["status"]
assert state["sync"]["status"] == "Synced" and state["sync"]["revision"] == sys.argv[1]
assert state["health"]["status"] == "Healthy"
assert any(row.get("hookPhase") == "Succeeded" and row.get("hookType") == "PostSync"
           for row in state["operationState"]["syncResult"]["resources"])
' "$revision"
echo "Argo CD synced the Helm release and passed PostSync at fixture revision $revision"

if [[ "$kafka" == true ]]; then
  "${app[@]}" create job "$name-producer-check" --from="cronjob/$name-kafka-producer"
  kubectl --context "$context" -n "$name" wait "job/$name-producer-check" \
    --for=condition=Complete --timeout=75s
  "${app[@]}" exec -i "deployment/$name-kafka-worker" -- python - <<'PYKAFKA'
from confluent_kafka import Consumer
from idea_finder.streaming import Settings

settings = Settings.from_env()
reader = Consumer({
    **settings.config(), "group.id": "kubernetes-verify", "auto.offset.reset": "earliest",
    "enable.auto.commit": False,
})
try:
    reader.subscribe([settings.topic])
    messages = reader.consume(4, timeout=20)
    assert len(messages) == 4 and all(message.error() is None for message in messages)
finally:
    reader.close()
PYKAFKA
  "${app[@]}" exec "deployment/$name-app" -- python -c '
import os
from pathlib import Path

from idea_finder.storage import Store

with Store.configured(Path(os.environ["IDEA_FINDER_DB"])).connect() as db:
    assert db.execute("SELECT count(*) AS n FROM stream_receipts").fetchone()["n"] == 4
'
  claim=$("${app[@]}" get pvc "$name-kafka" -o jsonpath='{.metadata.uid}')
  "${app[@]}" delete pod "$name-kafka-0" --timeout=60s
  kubectl --context "$context" -n "$name" rollout status "statefulset/$name-kafka" --timeout=100s
  "${app[@]}" exec "deployment/$name-kafka-worker" -- idea-finder-stream topics
  [[ $("${app[@]}" get pvc "$name-kafka" -o jsonpath='{.metadata.uid}') == "$claim" ]]
  echo "Kafka producer Job, worker receipts and broker PVC replacement passed"
else
  "${app[@]}" exec "deployment/$name-app" -- idea-finder ingest --provider demo
fi
"${app[@]}" exec "deployment/$name-app" -- idea-finder export > "$scratch/before.json"
"${app[@]}" create job "$name-backup-check" --from="cronjob/$name-postgresql-backup"
kubectl --context "$context" -n "$name" wait "job/$name-backup-check" --for=condition=Complete --timeout=75s
"${app[@]}" logs "job/$name-backup-check"
claim=$("${app[@]}" get pvc "$name-postgresql" -o jsonpath='{.metadata.uid}')
"${app[@]}" delete pod "$name-postgresql-0" --timeout=60s
kubectl --context "$context" -n "$name" rollout status "statefulset/$name-postgresql" --timeout=90s
"${app[@]}" exec "deployment/$name-app" -- idea-finder export | cmp "$scratch/before.json" -
[[ $("${app[@]}" get pvc "$name-postgresql" -o jsonpath='{.metadata.uid}') == "$claim" ]]
echo "Kubernetes backup job, PVC identity and export persistence passed"
