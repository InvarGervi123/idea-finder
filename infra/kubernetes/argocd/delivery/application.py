"""Render either local environment from the existing Idea Finder Helm chart."""

import argparse
import json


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
                "helm": {"valueFiles": ["values-delivery.yaml"]},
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
