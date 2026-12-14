import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40
UID = "11111111-2222-3333-4444-555555555555"

FAKE_TOOL = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as calls:
    calls.write(json.dumps([tool, *args]) + "\n")
if tool == "kubectl":
    if "view" in args:
        print(os.environ["CLUSTER"])
    elif "kube-system" in args:
        print(os.environ["LIVE_UID"])
    elif "get" in args:
        print(os.environ["APPLICATION"])
elif tool == "docker" and (
    "ps" in args or args[:2] == ["volume", "ls"] and os.environ.get("EXISTING_VOLUME")
):
    print("existing")
if os.environ.get("FAIL") in args:
    sys.exit(17)
"""


@pytest.fixture
def cli(tmp_path):
    root = tmp_path / "checkout"
    (root / "infra/platform").mkdir(parents=True)
    script = root / "infra/platform/platformctl.py"
    shutil.copyfile(ROOT / "infra/platform/platformctl.py", script)
    for name in ("compose.yaml", "compose.minimal.yaml", ".env.example"):
        shutil.copyfile(ROOT / name, root / name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("docker", "terraform", "kubectl", "helm", "bash", "timeout"):
        path = bin_dir / tool
        path.write_text(FAKE_TOOL.replace("/usr/bin/env python3", sys.executable))
        path.chmod(0o755)
    for helper in ("terraform/tf.sh", "disaster-recovery/recover.sh"):
        path = root / "infra" / helper
        path.parent.mkdir()
        shutil.copyfile(bin_dir / "docker", path)
        path.chmod(0o755)
    store = tmp_path / "archive"
    for profile in ("development", "staging"):
        (store / profile).mkdir(mode=0o700, parents=True)
    kubeconfig = tmp_path / "test.kubeconfig"
    kubeconfig.touch()
    (tmp_path / "staging.tfvars").touch()
    call_log = tmp_path / "calls"
    app = {
        "metadata": {"resourceVersion": "42"},
        "spec": {
            "destination": {
                "namespace": "idea-staging",
                "server": "https://kubernetes.default.svc",
            },
            "source": {
                "targetRevision": SHA,
                "helm": {"valuesObject": {"postgresql": {"enabled": False}}},
            },
        },
    }
    env = {
        "PATH": str(bin_dir),
        "IDEA_TF_KUBECONFIG": str(kubeconfig),
        "IDEA_TF_CONTEXT": "kind-test",
        "IDEA_TF_CLUSTER_UID": UID,
        "IDEA_TF_STATE_DIR": str(tmp_path),
        "IDEA_TF_CONFIG_DIR": str(tmp_path),
        "LIVE_UID": UID,
        "CLUSTER": json.dumps({"clusters": [{"cluster": {"server": "https://127.0.0.1:6443"}}]}),
        "CALLS": str(call_log),
        "DR_PYTHON": sys.executable,
    }

    def invoke(*args, **overrides):
        call_log.write_text("")
        result = subprocess.run(
            [sys.executable, script, *args],
            env={**env, "APPLICATION": json.dumps(app), **overrides},
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result, [json.loads(line) for line in call_log.read_text().splitlines()]

    return invoke, store, app, bin_dir


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("doctor", "config"),
        ("setup", "build"),
        ("deploy", "--no-build"),
        ("health", "exec"),
        ("logs", "--tail"),
    ],
)
def test_development_routes_to_minimal_compose(cli, action, expected):
    invoke, _, _, _ = cli
    result, calls = invoke("development", action)
    assert result.returncode == 0, result.stderr
    assert any(expected in call and "idea-development" in call for call in calls)


def test_usage_dependency_and_backend_failure(cli):
    invoke, _, _, bin_dir = cli
    result, calls = invoke("--help")
    assert result.returncode == 0
    assert "development,staging" in result.stdout
    assert calls == []
    result, _ = invoke("development", "health", FAIL="exec")
    assert result.returncode == 1
    assert "docker failed (exit 17)" in result.stderr
    (bin_dir / "docker").unlink()
    result, calls = invoke("development", "doctor")
    assert result.returncode == 1
    assert "Missing required commands: docker" in result.stderr
    assert calls == []


def test_development_archive_and_restore_guards(cli):
    invoke, store, _, _ = cli
    result, calls = invoke("development", "backup", "--store", str(store))
    assert result.returncode == 0, result.stderr
    assert calls[-1][:5] == [
        "recover.sh",
        "backup",
        "compose-minimal",
        str(store / "development"),
        "idea-development",
    ]
    target = "idea-development-r-demo"
    command = ("development", "recover", "--store", str(store), "--target", target, "--confirm")
    result, calls = invoke(*command, "wrong")
    assert result.returncode == 1
    assert "--confirm to match --target" in result.stderr
    assert calls == []
    result, calls = invoke(*command, target, EXISTING_VOLUME="1")
    assert result.returncode == 1
    assert "already has volume resources" in result.stderr
    assert all(call[0] != "recover.sh" for call in calls)
    result, calls = invoke(*command, target)
    assert result.returncode == 0, result.stderr
    assert calls[-1] == [
        "recover.sh",
        "restore",
        "compose-minimal",
        str(store / "development"),
        target,
        "-",
    ]


def test_staging_setup_and_sync_use_pinned_target(cli):
    invoke, _, app, _ = cli
    result, calls = invoke("staging", "setup")
    assert result.returncode == 0, result.stderr
    assert [call[1:] for call in calls if call[0] == "tf.sh"] == [
        ["platform", "init"],
        ["platform", "apply"],
        ["staging", "init"],
    ]
    result, calls = invoke("staging", "deploy")
    assert result.returncode == 0, result.stderr
    assert ["tf.sh", "staging", "apply"] in calls
    patch = json.loads(calls[-1][-1])
    assert patch[0]["value"] == "42"
    assert patch[1]["value"] == {"sync": {"revision": SHA}}
    app["operation"] = {"sync": {"revision": SHA}}
    result, calls = invoke("staging", "deploy")
    assert result.returncode == 1
    assert "already active" in result.stderr
    assert all("patch" not in call for call in calls)


def test_staging_refuses_wrong_cluster_before_mutation(cli):
    invoke, _, _, _ = cli
    for overrides, message in (
        ({"LIVE_UID": "wrong"}, "cluster UID mismatch"),
        (
            {"CLUSTER": '{"clusters":[{"cluster":{"server":"https://remote.example"}}]}'},
            "loopback Kind API",
        ),
    ):
        result, calls = invoke("staging", "setup", **overrides)
        assert result.returncode == 1
        assert message in result.stderr
        assert all(call[0] == "kubectl" for call in calls)


def test_staging_health_backup_and_recovery(cli):
    invoke, store, app, _ = cli
    result, calls = invoke("staging", "health")
    assert result.returncode == 1
    assert "PostSync-verified" in result.stderr
    assert all("exec" not in call for call in calls)
    app["status"] = {
        "sync": {"status": "Synced", "revision": SHA},
        "health": {"status": "Healthy"},
        "operationState": {
            "phase": "Succeeded",
            "syncResult": {
                "revision": SHA,
                "resources": [{"hookType": "PostSync", "hookPhase": "Succeeded"}],
            },
        },
    }
    result, calls = invoke("staging", "health")
    assert result.returncode == 0, result.stderr
    assert "deployment/idea-app" in calls[-1]
    result, calls = invoke("staging", "backup", "--store", str(store))
    assert result.returncode == 0, result.stderr
    assert calls[-1][:5] == [
        "recover.sh",
        "backup",
        "kubernetes",
        str(store / "staging"),
        "idea-staging",
    ]
    app["spec"]["source"]["helm"]["valuesObject"]["postgresql"]["enabled"] = True
    result, calls = invoke("staging", "backup", "--store", str(store))
    assert result.returncode == 1
    assert "Staging uses PostgreSQL" in result.stderr
    assert all(call[0] != "recover.sh" for call in calls)
    target = "idea-staging-r-demo"
    result, calls = invoke(
        "staging", "recover", "--store", str(store), "--target", target, "--confirm", target
    )
    assert result.returncode == 0, result.stderr
    assert calls[-1] == ["recover.sh", "restore", "kubernetes", str(store / "staging"), target, "-"]
