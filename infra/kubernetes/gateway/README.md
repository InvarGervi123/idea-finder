# Kong OSS API gateway

The opt-in gateway serves authenticated GET and HEAD requests for `/`,
`/healthz`, and `/readyz`. Send the key in the `apikey` header. Kong strips
the credential before forwarding and limits the consumer to 60 requests per
minute by default. Counters are local to the single replica and reset on
restart.

Provision a Kubernetes Secret named `idea-finder-gateway` in the release
namespace with an `api-key` entry. Use a randomly generated URL-safe key of
at least 32 characters. Set `gateway.existingSecret` to use another name.
Restart the gateway Deployment after rotating the Secret.

- Add `-f infra/kubernetes/gateway/values.yaml` to the Helm release options.
  The profile uses the existing [Istio setup](../mesh/README.md) for mTLS to
  the app. Set `mesh.enabled=false` for a standalone Helm deployment.
- Render the profile with `kubectl kustomize --enable-helm infra/kubernetes/gateway`.
- For Argo CD, use [application-gateway.yaml](../argocd/application-gateway.yaml)
  as the release's Application source and supply the app image digest.

For local access, port-forward the release's `<release>-gateway` ClusterIP
Service on port 8000. For network access, terminate TLS at a trusted proxy and
set `gateway.ingressPeers` to allow that proxy on port 8000. This listener
accepts HTTP from the proxy and uses Kong API-key authentication. Prometheus
scrapes the separate status listener when monitoring is enabled.
