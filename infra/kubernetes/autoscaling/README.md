# Kafka worker autoscaling

The autoscaling profile adds a KEDA ScaledObject to the existing Kafka and
PostgreSQL deployment. The ScaledObject targets the analysis workers. The
broker, database, producer schedule and Ollama retain their own lifecycle.

## Install

Install KEDA once per cluster using a platform administrator identity. KEDA's
external metrics API is cluster-scoped. If it already exists, configure that
installation to watch the application namespace and expose the operator's
metrics service. The application chart expects the service `keda-operator` and
pod label `app=keda-operator` in `kafka.autoscaling.operatorNamespace`.

Create the `idea-finder` namespace and provision its PostgreSQL and Grafana
Secrets using the [Kafka deployment guide](../../kafka/README.md). Then install
the checksum-pinned chart with the digest-pinned controller images.

```bash
curl -fsSL --max-time 30 https://kedacore.github.io/charts/keda-2.18.3.tgz -o keda-2.18.3.tgz
printf '%s  %s\n' 8c0eecd5e6f719a9378e903ee1d9bc54faf95ecba6c78985a61bba0a1f5e5729 keda-2.18.3.tgz | sha256sum -c -
helm upgrade --install keda ./keda-2.18.3.tgz -n keda --create-namespace \
  -f infra/kubernetes/autoscaling/keda-values.yaml --wait --timeout 3m
```

The operator watches `idea-finder` by default. Set `watchNamespace` for your
deployment. The chart restricts custom scale targets and cross-namespace
Secret access. Kubernetes API and webhook access are required. On clusters
that isolate KEDA with their own network policies, allow operator egress to
the application broker on TCP 9092 and ingress from the application's
Prometheus on TCP 8080. The application chart provides the corresponding
broker ingress and Prometheus egress. Kafka itself uses private plaintext
transport in this profile.

Choose one application deployment method. Use an application image built from
the streaming-capable source and reference it by digest in shared environments.

- Helm uses `-f infra/kubernetes/autoscaling/values.yaml`. For an existing
  installation, retain its release name, namespace, Secrets and claims.
- Kustomize uses `kubectl kustomize --enable-helm infra/kubernetes/autoscaling`.
  The overlay renders the `idea` release in the `idea-finder` namespace. Set the
  image in its Helm values before deploying to a shared environment.
- Argo CD uses [application-autoscaling.yaml](../argocd/application-autoscaling.yaml)
  and the updated `idea-finder` AppProject. Edit the image reference before
  syncing and install KEDA first. Git owns the ScaledObject and worker pod
  template. KEDA creates and owns the HPA, and the application source omits
  the worker replica field.

Provision the local Ollama model before starting the producer, or select the
offline `demo` provider for a synthetic check. The profile schedules sample
collection. Disable `kafka.producer.enabled` if producers run elsewhere.

An existing broker changes its advertised address to the namespace-qualified
Service name when autoscaling is enabled. Schedule for a singleton broker
restart and keep its claim attached. Use a positive initial minimum if
a worker must remain available during the rollout. To restore fixed replicas, remove the
ScaledObject first, confirm its owned HPA is gone, then deploy with
`kafka.autoscaling.enabled=false` and set `kafka.worker.replicas`.

## Tuning and monitoring

| Setting under `kafka.autoscaling` | Default in this profile | Effect |
| --- | ---: | --- |
| `minReplicas` | 0 | Scale to zero on an idle topic. Set 1 for a warm worker. |
| `maxReplicas` | 3 | Cap replicas at or below the configured partition count. |
| `lagThreshold` | 10 | Target lag per replica. A single pending record wakes the group. |
| `pollingInterval` | 15 s | KEDA's idle polling interval. The Kubernetes HPA controls scaling between positive counts. |
| `cooldownPeriod` | 300 s | Idle time before KEDA can return the Deployment to zero. |
| `scaleDownStabilization` | 180 s | Window for retaining higher HPA recommendations. |

The HPA adds at most two workers per 30 seconds and removes at most one per
minute between positive replica counts. KEDA handles activation and the final
transition to zero. Lag detects pending work, including uncommitted in-flight
records. Hot partitions can leave other workers idle, and concurrent workers
can saturate a shared Ollama server or PostgreSQL pool. Tune the replica cap
against model capacity and database connection limits. Wake-up includes
polling, pod startup, the consumer rebalance and any model cold start.

Prometheus scrapes the KEDA operator independently of worker pods and keeps
scaler metrics for this release. The **Idea Finder Kafka autoscaling** Grafana
dashboard shows the HPA lag signal, trigger activity, ready worker scrapes and
scaler errors. KEDA can cap the HPA signal at the partition limit. Use Kafka's
`kafka-consumer-groups.sh --describe --group <group>` from an authorized Kafka
client to inspect raw lag by partition.
Check the actual Deployment and HPA with `kubectl get deploy,hpa,scaledobject`.
Check `Ready` and `Active` on the ScaledObject and investigate broker reachability
if lag metrics disappear. At zero, a broker or KEDA outage prevents wake-up until
the dependency recovers. Use a positive minimum if that dependency or wake-up
latency is unacceptable.

The scaler names the topic explicitly and uses `earliest`, matching the worker
when a partition has no committed offset. A new group can process retained
history. KEDA 2.18.3 uses the partition end offset to estimate lag when a group
offset is missing. If retention has already emptied that partition, the
estimate can keep a worker awake until new traffic establishes an offset.
Preserve group identity, its offsets and PostgreSQL receipts during
rollouts. The worker stops fetching after SIGTERM and has 120 seconds for
shutdown. If work outlasts termination or a rebalance invalidates a commit, the
next owner can replay it. The PostgreSQL transaction commits the receipt and
result before the worker commits the offset. A crash before that transaction
commits can repeat an external inference request. Dead-letter delivery can
also repeat when acknowledgement succeeds before the offset commit. Monitor
retention and sustained lag so records remain available until processing.
