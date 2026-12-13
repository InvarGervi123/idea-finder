# Distributed tracing verification

Local runs used Compose and the `kind-chaoslab` Kubernetes context with the
digest-pinned OpenTelemetry Collector 0.153.0 and Jaeger 2.22.0. The live
Jaeger v3 API returned these traces during the smoke tests.

| Environment and scenario | Trace ID | Assertions |
| --- | --- | --- |
| Compose dashboard | `13ec81c0c6eff71396a05c4c9b3e879a` | Supplied remote parent, HTTP server span, two SQLite child spans |
| Compose collection | `67e6535000bedece5fea1f4d8943d44d` | Collection source and HTTP client hierarchy, 429 marked as an error |
| Compose successful ingest | `9d0a604f79114e210571175892eae367` | Ingest, SQLite, classify, inference, HTTP client and receiving span |
| Compose failed ingest | `b2c897d30aa46400bc7f72cb3cf48292` | Failing inference HTTP 503 and error status on ancestors through ingestion |
| Compose after Collector restart | `d8b9ff2d8bb1599e0cda9d9600f420a2` | Fresh dashboard trace received |
| Kind dashboard | `15770b43f75ac464e9d2dc189b09649e` | Remote parent and SQLite hierarchy after Helm rollout |
| Kind failed ingest | `cf0686a3c01829d40ab3e4084ea934d3` | Client and receiving span IDs matched across the HTTP fixture, with error statuses |
| Kind Kustomize dashboard | `a41c34d15e9b19e29f9066038f1cd9a6` | Standalone overlay exported the remote parent and SQLite spans |
| Argo CD dashboard | `bb931460a238a099cb4d71f2a303dd63` | Dashboard and SQLite spans from the Git-synced deployment |
| Argo CD failed ingest | `218e1a8fa44edd087df63b8e3b087368` | Parent IDs and error status from the Git-synced deployment |

Jaeger payload checks found no private marker in the tested traces. During the
Compose Collector stop, the dashboard returned HTTP 200, demo ingestion
completed and exported three relevant SQLite records, and metrics remained
scrapable. The separate existing Compose smoke verified Grafana, Prometheus,
data quality, and SQLite backup and restore. All 40 Python tests passed.
Ruff, mypy, dependency consistency, Compose/Ansible validation, Helm lint, and
Kustomize server-side dry run passed. The HTTP performance and data-quality
gates passed, together with demo ingestion and export. The five Compose fault scenarios
and Kind rollback and replacement checks also passed.

The isolated Argo CD release synced GitHub commit
`3df26ce9c3ef3568ac5f6a4b0db950c24d9051ce` with operation phase `Succeeded`
and application state `Synced` and `Healthy`. The app image was built locally
and preloaded into Kind. Monitoring was enabled in that release. The standalone
Kustomize test deployed the same tracing workloads into another restricted
namespace and passed the same four trace checks.

Reproduce with the commands in the [tracing runbook](../infra/tracing/README.md).
On a disposable Kind cluster with local app, Ollama and monitoring images
already loaded, run the existing GitOps drill:

```sh
infra/kubernetes/argocd/delivery/install.sh kind-NAME
timeout 700 infra/kubernetes/argocd/delivery/drill.sh kind-NAME
```

The [GitHub Actions run for the implementation](https://github.com/OpenTechIL/idea-finder/actions/runs/49103102863)
includes the Compose trace/outage check and runs the Kind trace check after
Argo CD stages the local Git fixture.

The live write and query path used fixture responses for the publisher and
Ollama endpoints. Trace IDs record the observations from the disposable local
stacks and can expire or disappear when those stacks are restarted.
