#!/usr/bin/env python3
"""Run the Idea Finder platform on a workstation."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
TF = ROOT / "infra/terraform/tf.sh"
DR = ROOT / "infra/disaster-recovery/recover.sh"
READY = """from http.client import HTTPConnection
for route in ("/healthz", "/readyz"):
    connection = HTTPConnection("127.0.0.1", 8000, timeout=5)
    try:
        connection.request("GET", route)
        with connection.getresponse() as response:
            if response.status != 200 or b'"ok"' not in response.read():
                raise SystemExit(f"{route} failed (HTTP {response.status})")
    finally:
        connection.close()
"""


class PlatformError(Exception):
    pass


def run(*args, capture=False, timeout=60):
    result = subprocess.run(
        args, cwd=ROOT, text=True, stdout=subprocess.PIPE if capture else None, timeout=timeout
    )
    if result.returncode:
        raise PlatformError(f"{Path(args[0]).name} failed (exit {result.returncode}).")
    return result.stdout.strip() if capture else None


def require(*tools):
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise PlatformError(f"Missing required commands: {', '.join(missing)}.")


def absolute_setting(name, default="", *, directory=False):
    path = Path(os.environ.get(name, default))
    if not path.is_absolute() or not (path.is_dir() if directory else path.is_file()):
        raise PlatformError(f"Set {name} to an existing absolute path.")
    return path


def docker():
    # Use the workstation socket even when the user's default Docker context is remote.
    for name in ("DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        os.environ.pop(name, None)
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    require("docker")
    run("docker", "compose", "version", capture=True)
    run("docker", "info", "--format", "{{.ServerVersion}}", capture=True)


def compose(target, config):
    return (
        "docker",
        "compose",
        "--project-directory",
        ROOT,
        "-p",
        target,
        "-f",
        ROOT / "compose.yaml",
        "-f",
        ROOT / "compose.minimal.yaml",
        "--env-file",
        config,
    )


def clean_compose_environment():
    # Use the same interpolation inputs for deployment, snapshot and recovery.
    variables = set()
    for file in ("compose.yaml", "compose.minimal.yaml"):
        variables.update(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", (ROOT / file).read_text()))
    for name in list(os.environ):
        if name.startswith("COMPOSE_") or name in variables:
            del os.environ[name]
    # This profile uses only the two declared Compose files. Secrets belong to
    # other deployment profiles and must not silently add a third file.
    os.environ.pop("DR_SECRET_DIR", None)


def development(args, target, store):
    config = ROOT / ".env.example"
    if args.action != "recover":
        config = absolute_setting("PLATFORM_COMPOSE_ENV", str(config))
    clean_compose_environment()
    docker()
    command = compose(target, config)
    match args.action:
        case "doctor":
            run(*command, "config", "--quiet")
        case "setup":
            run(*command, "config", "--quiet")
            run(*command, "build", "app", timeout=900)
        case "deploy":
            run(*command, "up", "-d", "--wait", "--wait-timeout", "120", "--no-build", timeout=150)
            run(*command, "exec", "-T", "app", "python", "-c", READY)
        case "health":
            run(*command, "exec", "-T", "app", "python", "-c", READY)
        case "logs":
            if not run(*command, "ps", "--all", "--quiet", "app", capture=True):
                raise PlatformError(f"No app container in {target}. Deploy development first.")
            run(*command, "logs", "--tail", "100", "app")
        case "backup":
            run(DR, "backup", "compose-minimal", store, target, config, timeout=420)
        case "recover":
            for resource in ("container", "volume", "network"):
                if run(
                    "docker",
                    resource,
                    "ls",
                    "--quiet",
                    "--filter",
                    f"label=com.docker.compose.project={target}",
                    capture=True,
                ):
                    raise PlatformError(
                        f"Compose project {target} already has {resource} resources."
                    )
            run(DR, "restore", "compose-minimal", store, target, "-", timeout=720)


def staging_context():
    require("kubectl")
    config = absolute_setting("IDEA_TF_KUBECONFIG")
    context = os.environ.get("IDEA_TF_CONTEXT", "")
    uid = os.environ.get("IDEA_TF_CLUSTER_UID", "")
    if not context.startswith("kind-") or not re.fullmatch(r"[a-f0-9-]{36}", uid):
        raise PlatformError(
            "Set IDEA_TF_CONTEXT to a Kind context and IDEA_TF_CLUSTER_UID to its UID."
        )
    kube = ("kubectl", "--kubeconfig", config, "--context", context, "--request-timeout=20s")
    server = run(*kube, "config", "view", "--minify", "-o", "json", capture=True)
    cluster = json.loads(server)["clusters"][0]["cluster"]
    endpoint = urlsplit(cluster["server"])
    if (
        endpoint.scheme != "https"
        or endpoint.hostname not in {"127.0.0.1", "::1"}
        or cluster.get("proxy-url")
    ):
        raise PlatformError("Staging requires a loopback Kind API endpoint without a proxy.")
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        os.environ.pop(name, None)
    live_uid = run(
        *kube, "get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}", capture=True
    )
    if live_uid != uid:
        raise PlatformError("Kubernetes cluster UID mismatch. Verify your kubeconfig and context.")
    os.environ.update(DR_KUBECONFIG=str(config), DR_CONTEXT=context)
    return kube


def terraform(action):
    require("terraform")
    absolute_setting("IDEA_TF_STATE_DIR", directory=True)
    config = absolute_setting("IDEA_TF_CONFIG_DIR", directory=True)
    if not (config / "staging.tfvars").is_file():
        raise PlatformError(
            "Create staging.tfvars in IDEA_TF_CONFIG_DIR using the onboarding guide."
        )
    for name in list(os.environ):
        if name.startswith(("TF_CLI_ARGS", "TF_VAR_")) or name == "TF_WORKSPACE":
            del os.environ[name]
    if action == "doctor":
        run("terraform", "version", capture=True)
        return
    if action == "setup":
        run(TF, "platform", "init", timeout=300)
        run(TF, "platform", "apply", timeout=900)
        run(TF, "staging", "init", timeout=300)
    else:
        run(TF, "staging", "apply", timeout=600)


def healthy(app, revision):
    status = app.get("status", {})
    sync = status.get("sync", {})
    operation = status.get("operationState", {})
    result = operation.get("syncResult", {})
    return (
        not app.get("operation")
        and sync.get("status") == "Synced"
        and sync.get("revision") == revision
        and status.get("health", {}).get("status") == "Healthy"
        and operation.get("phase") == "Succeeded"
        and result.get("revision") == revision
        and any(
            row.get("hookType") == "PostSync" and row.get("hookPhase") == "Succeeded"
            for row in result.get("resources", [])
        )
    )


def staging(args, target, store):
    kube = staging_context()
    workload = (*kube, "-n", target)
    if args.action in {"doctor", "setup", "deploy"}:
        terraform(args.action)
        if args.action != "deploy":
            return
    if args.action == "logs":
        run(*workload, "logs", "deployment/idea-app", "--tail=100")
        return
    if args.action == "recover":
        require("helm")
        run(DR, "restore", "kubernetes", store, target, "-", timeout=900)
        return

    argo = (*kube, "-n", "argocd")
    resource = "application/idea-staging"
    app = json.loads(run(*argo, "get", resource, "-o", "json", capture=True))
    spec = app["spec"]
    revision = spec["source"]["targetRevision"]
    if (
        not re.fullmatch(r"[a-f0-9]{40}", revision)
        or spec["destination"].get("namespace") != target
        or spec["destination"].get("server") != "https://kubernetes.default.svc"
    ):
        raise PlatformError(
            "Expected the Terraform-managed staging application and a pinned revision."
        )
    ready = healthy(app, revision)
    if args.action == "deploy":
        if ready:
            print(f"Staging is already healthy at {revision}.")
        elif app.get("operation"):
            raise PlatformError("An Argo CD operation is already active. Check staging health.")
        else:
            patch = [
                {
                    "op": "test",
                    "path": "/metadata/resourceVersion",
                    "value": app["metadata"]["resourceVersion"],
                },
                {"op": "add", "path": "/operation", "value": {"sync": {"revision": revision}}},
            ]
            run(*argo, "patch", resource, "--type=json", "-p", json.dumps(patch))
            print(f"Argo CD accepted sync for {revision}. Use staging health to verify completion.")
        return
    if not ready:
        raise PlatformError(f"Argo CD has no healthy, PostSync-verified deployment at {revision}.")
    if args.action == "health":
        run(*workload, "exec", "deployment/idea-app", "--", "python", "-c", READY)
        return

    values = spec["source"]["helm"]["valuesObject"]
    if values.get("postgresql", {}).get("enabled"):
        raise PlatformError("Staging uses PostgreSQL. See infra/postgresql/README.md for backup.")
    if values.get("app", {}).get("storage", {}).get("existingClaim"):
        raise PlatformError("Staging recovery requires chart-managed app storage.")
    # The Helm recovery target is independent of Argo and uses the same values.
    with tempfile.TemporaryDirectory(prefix="idea-platform-") as directory:
        config = Path(directory) / "values.json"
        config.write_text(json.dumps(values))
        run(DR, "backup", "kubernetes", store, target, config, timeout=420)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("development", "staging"))
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("doctor", "setup", "deploy", "health", "logs", "backup", "recover"):
        command = actions.add_parser(action)
        if action in {"backup", "recover"}:
            command.add_argument("--store", type=Path, required=True, help="Absolute archive root")
        if action == "recover":
            command.add_argument("--target", required=True, help="Fresh project or namespace")
            command.add_argument("--confirm", required=True, help="Repeat the exact target name")
    args = parser.parse_args()
    target = f"idea-{args.profile}"
    try:
        store = None
        if args.action == "recover":
            if not re.fullmatch(f"{target}-r-[a-z0-9]{{1,10}}", args.target):
                raise PlatformError(
                    f"Use a fresh target named {target}-r-<1 to 10 letters/digits>."
                )
            if args.confirm != args.target:
                raise PlatformError("Recovery requires --confirm to match --target exactly.")
            target = args.target
        if args.action in {"backup", "recover"}:
            python = os.environ.get("DR_PYTHON", "python3")
            require(python, "bash", "timeout")
            store = args.store / args.profile
            if (
                not args.store.is_absolute()
                or not store.is_dir()
                or store.is_symlink()
                or store.stat().st_mode & 0o077
            ):
                raise PlatformError(
                    f"Create a private archive directory at <absolute store>/{args.profile}."
                )
            try:
                run(python, "-c", "import idea_finder.backup", capture=True)
            except PlatformError as exc:
                raise PlatformError(
                    "Install Idea Finder and set DR_PYTHON to its interpreter."
                ) from exc
        if args.profile == "development":
            development(args, target, store)
        else:
            staging(args, target, store)
        print(f"{args.profile} {args.action} complete.")
    except (
        PlatformError,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        subprocess.TimeoutExpired,
    ) as exc:
        detail = (
            f"Timed out running {Path(exc.cmd[0]).name}."
            if isinstance(exc, subprocess.TimeoutExpired)
            else str(exc)
        )
        print(f"platform {args.profile} {args.action}: {detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
