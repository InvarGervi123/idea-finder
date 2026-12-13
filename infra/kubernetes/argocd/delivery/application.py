"""Render either local environment from the existing Idea Finder Helm chart."""

import argparse
import json
import os


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=("staging", "production"))
    args = parser.parse_args()
    name = f"idea-{args.environment}"
    value = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {"name": name, "namespace": "argocd"},
        "spec": {
            "project": "idea-delivery",
            "source": {
                "repoURL": "git://idea-gitops-repo.argocd.svc.cluster.local/release.git",
                "targetRevision": args.environment,
                "path": "infra/kubernetes/chart",
                "helm": {
                    "valuesObject": {
                        "app": {
                            "image": os.getenv("GITOPS_APP_IMAGE", "idea-finder:local"),
                            "imagePullPolicy": "Never",
                        },
                        "ollama": {"image": "ollama/ollama:0.40.21", "imagePullPolicy": "Never"},
                        "prometheus": {
                            "image": "prom/prometheus:v3.13.6-distroless",
                            "imagePullPolicy": "Never",
                        },
                        "grafana": {"image": "grafana/grafana:13.3.2", "imagePullPolicy": "Never"},
                        "delivery": {"postSync": True},
                    }
                },
            },
            "destination": {"server": "https://kubernetes.default.svc", "namespace": name},
            "syncPolicy": {
                "automated": {"prune": True, "selfHeal": True, "allowEmpty": False},
                "retry": {"limit": 0},
                "syncOptions": ["PruneLast=true", "FailOnSharedResource=true"],
            },
        },
    }
    print(json.dumps(value))


if __name__ == "__main__":
    main()
