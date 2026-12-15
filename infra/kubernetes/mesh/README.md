# Istio service mesh

The opt-in profile injects sidecars into the dashboard, bundled Ollama,
Prometheus, Grafana, the Kafka worker and the Argo CD PostSync check when those
components are enabled. Istio CNI keeps application pods compatible with
Restricted Pod Security. Deploy in a namespace without namespace-wide sidecar
injection or ambient enrollment so only these workloads participate.

Each participant has a dedicated service account. Vault-enabled workloads keep
their existing dedicated accounts and projected Vault tokens. Inbound mesh
traffic requires mutual TLS and an explicit allow rule for the source service
account, port, HTTP method and path.

| Caller | Allowed traffic |
| --- | --- |
| Release mesh client | Dashboard, static assets and health via GET/HEAD |
| Dashboard and Kafka worker | Ollama model listing and chat inference |
| Prometheus | Dashboard and worker metrics |
| Grafana | Prometheus query and discovery APIs |
| PostSync check | The specific health, dashboard and metrics endpoints it verifies |

Routing stays within the release namespace. Dashboard health and metrics have
5-second deadlines, other dashboard and monitoring routes have 15-second
deadlines, and Ollama has a 120-second deadline. Envoy retries are disabled,
including for inference POSTs. Caller deadlines still apply.

Kafka brokers, topic setup jobs, producers, PostgreSQL, backups, Vault, KEDA
and Collector/Jaeger continue to use their existing transports, credentials
and policies. The worker participates so it can authenticate to Ollama.
The profile creates no public gateway. Control who can deploy pods under the
mesh-client service account and who can use Kubernetes exec or port-forward.

## Install the platform

Check the [Istio compatibility table](https://istio.io/latest/docs/releases/supported-releases/).
Use the existing kube context. The example uses the pinned Linux amd64 release
archive. Use the corresponding archive and published checksum for other
architectures. The values pin Istiod, CNI, the proxy and validation image.

```bash
version=1.32.1
archive="istio-${version}-linux-amd64.tar.gz"
work=$(mktemp -d)
curl -fsSL --max-time 90 \
  "https://github.com/istio/istio/releases/download/${version}/${archive}" \
  -o "$work/$archive"
(cd "$work" && printf '%s  %s\n' \
  8bacf029d2aa34503d0af3ed90e4fb1d2721d461840aa4557c0e858a0e3abb50 "$archive" |
  sha256sum -c -)
tar -xzf "$work/$archive" -C "$work"
charts="$work/istio-$version/manifests/charts"

helm upgrade --install istio-base "$charts/base" \
  -n istio-system --create-namespace --wait --timeout 2m
helm upgrade --install istio-cni "$charts/istio-cni" -n istio-system \
  -f infra/kubernetes/mesh/cni-values.yaml --wait --timeout 2m
helm upgrade --install istiod "$charts/istio-control/istio-discovery" -n istio-system \
  -f infra/kubernetes/mesh/istiod-values.yaml --wait --timeout 2m
```

For a different application namespace or cluster DNS suffix, edit the Collector
FQDN of the idea-otel provider in the Istiod values. Set mesh.clusterDomain and
mesh.controlPlaneNamespace to match the platform. On a shared installation,
merge the provider into the platform configuration. Use a single release with
the bundled tracing stack in each namespace.

## Deploy the application

Provision the usual application and Grafana secrets. Use the application
image digest from release engineering or load a fixed local image into Kind.
Keep the existing release name and namespace during migration and budget a
maintenance window for singleton Recreate deployments. Pass existing values
files before the mesh overlay to preserve Kafka, PostgreSQL, Vault and KEDA
settings. Follow the [autoscaling runbook](../autoscaling/README.md) for KEDA.

```bash
helm upgrade --install idea infra/kubernetes/chart -n idea-finder \
  -f infra/kubernetes/mesh/values.yaml \
  --set-string app.image="$APP_IMAGE" --wait --timeout 5m
```

The profile enables the existing Collector and Jaeger stack. Set only
mesh.enabled=true to enroll services with tracing disabled.

For Kustomize, render with `kubectl kustomize --enable-helm infra/kubernetes/mesh`.
Set the release name and application image in the environment overlay, inspect
the output and apply it. For Argo CD, use
[application-mesh.yaml](../argocd/application-mesh.yaml) as the alternative
source for the existing release. Set its image digest and add environment
values files as needed. Apply the updated AppProject and sync once the platform
and secrets are ready. Native sidecar lifecycle lets the PostSync Job finish
when its check exits. Leave delivery.postSync disabled for direct Helm
installation, where the Argo CD Job would otherwise start with the workloads.

## Check traffic and telemetry

- Use `kubectl get pods` and `istioctl proxy-status` to check the participating
  pods. Sidecars connect to Istiod on TCP 15012 for certificates and xDS.
- Run a test pod with the release's <release>-mesh-client service account and
  pod labels sidecar.istio.io/inject=true, idea-finder.io/mesh=<release>,
  app.kubernetes.io/name=idea-finder, app.kubernetes.io/instance=<release>,
  and app.kubernetes.io/component=mesh-client. Call
  `http://<release>-app:8000/readyz` and `/?lang=en` and expect HTTP 200.
  GET /metrics and POST / should return HTTP 403. Use the same labels with
  another service account to verify HTTP 403 for GET /. Disable injection
  on a test pod with the authorized service account and expect a transport
  failure. These cases exercise the policies with the same network selectors.
- On the client, use `istioctl proxy-config routes POD -n NAMESPACE -o json`
  to check deadlines and retry counts. Use `istioctl proxy-config secret POD
  -n NAMESPACE` on the app proxy to verify its active certificates.
- Prometheus scrapes the application over the mesh and its own Envoy over
  loopback. Query `up{job=~"idea-finder|idea-finder-mesh"}` and
  `istio_requests_total`. The **Idea Finder Mesh** Grafana dashboard
  covers traffic observed by the Prometheus proxy, including scrapes and
  Grafana queries. Operators can port-forward to Grafana and Jaeger.
- With tracing enabled, the app proxy exports a 5% sample via OTLP/HTTP
  into the existing Collector and Jaeger. App and proxy spans can have
  separate trace IDs. Enable the existing trusted-context option only for
  a trusted caller boundary.

Envoy HTTP 403 with RBAC: access denied means the request missed the
allowlist. For a reset or 503, check the CNI, injector, readiness, certificate
state and service endpoints. Run `istioctl analyze -n NAMESPACE` for manifest
diagnostics. For missing spans or rejected listeners, check the Collector host,
TCP 4318, provider name, exporter timeout, network policy and sampling rate.
Kind's default networking can allow traffic that an enforcing CNI would block.

## Roll back

For Helm, remove the overlay or upgrade using the same application values
with mesh.enabled=false. Keep separately required tracing values. A previous
Helm revision works when it contains the desired non-mesh settings. For Argo CD,
revert the values and sync with prune enabled for the mesh resources. For
Kustomize, apply the baseline render and remove mesh-only Istio objects,
NetworkPolicies and service accounts using the saved mesh render as an inventory.
Retain PVCs, Secrets, the database, Kafka broker and the KEDA ScaledObject.

Wait for the app and worker rollout, verify readiness and check metrics and
consumer offsets using the original profile. Keep Istio running until injected
pods and jobs have been replaced or completed. Remove the Istio platform Helm
releases only if no other applications depend on them.
