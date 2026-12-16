# Final system validation

Validation started from `feature/ci-optimization` at `8bb63c6757c354ae770879ec83b7d36967009362`.
The historical feature results in [Project state](../PROJECT_STATE.md) record
the earlier render checks and incomplete runtime probes. The base revision's
[CI run](https://github.com/OpenTechIL/idea-finder/actions/runs/49774662007)
was in progress when reviewed, and its [release engineering run](https://github.com/OpenTechIL/idea-finder/actions/runs/49774662202)
had succeeded. The prior [system integration report](system-integration.md)
records successful hosted regression on an earlier revision.

The runtime probes reused the existing `kind-chaoslab` cluster and cached
workload images in disposable namespaces. Kong used Istio. OpenCost was
checked with Istio disabled. Kyverno and Litmus used their own namespaces.
The k6 runner used a disposable SQLite fixture and a loopback dashboard.
No paid infrastructure or services were provisioned.

| Component | Observed result | Remaining scope |
| --- | --- | --- |
| Kong 3.9.1 | The pinned image rejected route regexes beginning with `~^`. After moving the leading slash immediately after `~`, the meshed gateway returned 200 for HEAD `/healthz` and GET `/readyz` and `/`, 401 without a key, 404 for POST and nonmatching paths, and 429 on the fourth authenticated request with a limit of three per minute. The status endpoint exposed counters for 200, 401, and 429. | Prometheus ingestion, direct credential-stripping observation, key rotation, and live Argo CD sync. |
| Argo Rollouts 1.11.0 | The PostgreSQL-backed stable revision became healthy. A pod-template annotation triggered a canary with Istio weights 80/20. The AnalysisRun succeeded on all three Prometheus measurements. The new stable hash was `797478874`, the Rollout returned to Healthy, and weights returned to 100/0. | Failed-analysis abort, rollback, application version changes, and live Argo CD sync. |
| Kyverno 1.20.0 | Server dry-run admitted the compliant Pod and denied the insecure CronJob with `K8S_POD_ISOLATION`. The corrected JSONPath readiness wait succeeded on a fresh policy. | Other live rule decisions, injected sidecars, and live Argo CD sync. |
| OpenCost 1.121.5 | Kubernetes accepted the rendered profile in a server dry run. The image was absent from the node cache and a single bounded pull timed out. | Runtime metrics, Prometheus and Grafana integration, and live Argo CD sync. |
| LitmusChaos 3.0.0 | UID 10001 could not traverse the pinned image's `/litmus` directory. Running the Litmus init container as the directory owner (UID 1000) let the Job complete. Litmus deleted `idea-finder-app-795dc7d77c-5l2x4`, recorded `Pass`, and the verifier confirmed that replacement `idea-finder-app-795dc7d77c-7gtd6` passed readiness. | Live Argo CD sync. |
| k6 1.6.0 | Completed the partial binary cache and ran the workload once. All 600 requests succeeded at 20 requests/s over 30 seconds. HTTP p95 was 12.91 ms with zero failed requests, passing all three thresholds. | This measures a synthetic local dashboard fixture. The workload exercises GET `/`. |

The existing GitHub Actions workflows own the remaining automated regression.
