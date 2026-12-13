# ADR 0002: Use Compose locally and Helm for cluster deployments

**Status** Accepted

One app image, dashboard definition and metrics contract support both runtimes.
Compose is the default for one host. Helm stays optional for Kubernetes and
its stateful workloads remain singleton. Argo CD templates allow reconciliation
where a cluster operator already runs Argo CD.

The default can be validated by a single Compose command. Kubernetes adds
convenient rollout controls and imposes control plane and storage overhead.
Multiple app replicas would need a revised concurrency and storage design.
Minimal profiles can omit monitoring and local inference where appropriate.
The prior resource test ran the app with the shipped 128 MiB Compose limit.
