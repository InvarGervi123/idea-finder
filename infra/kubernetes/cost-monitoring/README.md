# Opt-in OpenCost

Use the existing monitoring release and its Grafana dashboard **Estimated Kubernetes costs**. Keep the Istio profile disabled.

- Helm `helm upgrade --install idea-finder infra/kubernetes/chart -n idea-finder -f infra/kubernetes/cost-monitoring/values.yaml`. Include your normal release values.
- Kustomize `kubectl kustomize --enable-helm infra/kubernetes/cost-monitoring | kubectl apply -f -`. Match the overlay's release name and namespace to your deployment.
- Argo CD Apply `project-cost-monitoring.yaml` and use `application-cost-monitoring.yaml` in place of the existing Idea Finder Application. Set the application image digest and sync manually.

The dashboard multiplies running pods' regular container requests by local USD
rates (0.03 per core-hour and 0.004 per GiB-hour by default). It estimates CPU
and RAM reservations per pod, excluding usage, init containers, idle capacity,
storage, and network charges. OpenCost has read-only access to cluster metadata.
Set `costMonitoring.apiServerCIDRs` to restrict API egress to your Kubernetes
Service and control-plane endpoint ranges. No cloud accounts or billing APIs
are used.

Disable the Helm flag or switch back to the base overlay or Application and
prune the OpenCost resources, including its ClusterRole and binding.
