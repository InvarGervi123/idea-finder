# Local pod recovery drill

Use an existing local cluster and a disposable namespace. Create the namespace
and standalone Litmus result API with `kubectl apply -f infra/kubernetes/chaos/bootstrap.yaml`.
If Litmus already owns the ChaosResult CRD, create only the Namespace from that file.

Install the existing chart as `idea-finder` in `idea-finder-chaos` with
`-f infra/kubernetes/profiles/minimal.yaml` and a locally available app image.
For Argo CD, use the separate [project](../argocd/project-chaos.yaml) and
[application](../argocd/application-chaos.yaml) and set that image on the Application.

Once the single app pod is Ready, set `chaos.targetPod` to its exact name in the
Helm upgrade or Argo CD Helm parameters and sync manually. The Job succeeds
when Litmus records a pass and a replacement pod passes the existing readiness
probe. Read the Job's `verify` log for the replacement name. Clear the parameter
and prune the drill resources after collecting the result.
