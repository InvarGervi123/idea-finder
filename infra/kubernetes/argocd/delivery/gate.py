"""Check that staging passed the PostSync hook for exactly the candidate commit."""

import json
import re
import sys
from typing import Any


def eligible(application: dict[str, Any], candidate: str) -> bool:
    status = application.get("status", {})
    sync = status.get("sync", {})
    op = status.get("operationState", {})
    result = op.get("syncResult", {})
    spec = application.get("spec", {})
    return bool(
        re.fullmatch(r"[0-9a-f]{40}", candidate)
        and application.get("metadata", {}).get("name") == "idea-staging"
        and spec.get("project") == "idea-delivery"
        and spec.get("destination", {}).get("namespace") == "idea-staging"
        and spec.get("source", {}).get("targetRevision") == "staging"
        and sync.get("status") == "Synced"
        and sync.get("revision") == candidate
        and status.get("health", {}).get("status") == "Healthy"
        and op.get("phase") == "Succeeded"
        and result.get("revision") == candidate
        and any(
            resource.get("kind") == "Job"
            and resource.get("namespace") == "idea-staging"
            and resource.get("name") == "idea-staging-release-check"
            and resource.get("hookType") == "PostSync"
            and resource.get("hookPhase") == "Succeeded"
            for resource in result.get("resources", [])
        )
    )


if __name__ == "__main__":
    if not eligible(json.load(sys.stdin), sys.argv[1]):
        sys.exit("Promotion blocked: staging has no successful PostSync for this candidate.")
