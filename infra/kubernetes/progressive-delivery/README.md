# Progressive delivery

Use this profile for a fresh PostgreSQL-backed release with [Istio](../mesh/README.md).
It replaces the app Deployment with an Argo Rollout and uses per-pod temporary
storage for the app. Provision the existing PostgreSQL and Grafana Secrets.
For an existing release, plan the Deployment-to-Rollout cutover and migrate
SQLite data to PostgreSQL first. Keep schema changes compatible with both app
versions during the canary.

Install the pinned CRDs and a namespace-scoped controller with
`./infra/kubernetes/progressive-delivery/install-controller.sh CONTEXT NAMESPACE`
after creating the namespace. Apply the profile with Helm using
`-f infra/kubernetes/progressive-delivery/values.yaml`, or render it with
`kubectl kustomize --enable-helm infra/kubernetes/progressive-delivery`.
For Argo CD, use [application-progressive-delivery.yaml](../argocd/application-progressive-delivery.yaml)
with the namespace and release names shown there, and supply an app image digest.

The first version establishes stable. Each later update sends 20% of app traffic
to the canary. The existing Prometheus must return three successful scrapes of
the ready canary's metrics endpoint. A failed analysis or missed progress
deadline aborts the update and restores stable traffic. Inspect the Rollout and
its AnalysisRun with `kubectl get rollout,analysisrun`. Revert the desired
pod template to the last healthy revision in Git or Helm to clear the aborted
revision. That revert preserves the PostgreSQL database.
