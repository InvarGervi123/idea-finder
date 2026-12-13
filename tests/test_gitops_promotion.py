import runpy
from pathlib import Path

GATE = Path("infra/kubernetes/argocd/delivery/gate.py")


def test_production_gate_requires_healthy_exact_commit_and_successful_postsync():
    eligible = runpy.run_path(str(GATE))["eligible"]
    revision = "a" * 40
    resource = {
        "kind": "Job",
        "namespace": "idea-staging",
        "name": "idea-staging-release-check",
        "hookPhase": "Succeeded",
        "hookType": "PostSync",
    }
    result = {"revision": revision, "resources": [resource]}
    operation = {"phase": "Succeeded", "syncResult": result}
    app = {
        "metadata": {"name": "idea-staging"},
        "spec": {
            "project": "idea-delivery",
            "destination": {"namespace": "idea-staging"},
            "source": {"targetRevision": "staging"},
        },
        "status": {
            "sync": {"revision": revision, "status": "Synced"},
            "health": {"status": "Healthy"},
            "operationState": operation,
        },
    }
    assert eligible(app, revision)
    assert not eligible(app, "b" * 40)
    result["revision"] = "b" * 40
    assert not eligible(app, revision)
    result["revision"] = revision
    operation["phase"] = "Failed"
    assert not eligible(app, revision)
    operation["phase"] = "Succeeded"
    resource["hookType"] = "Sync"
    assert not eligible(app, revision)
