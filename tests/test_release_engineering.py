import importlib
import json
import subprocess
import tarfile
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

RELEASE = Path(__file__).resolve().parents[1] / "infra/release"


@pytest.fixture
def release_modules(monkeypatch):
    monkeypatch.syspath_prepend(str(RELEASE))
    return importlib.import_module("release"), importlib.import_module("gitops")


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("feat(api): add endpoint", "", "1.3.0"),
        ("fix: repair startup", "", "1.2.4"),
        ("fix!: remove API", "", "2.0.0"),
        ("Update client", "BREAKING CHANGE: remove old endpoint", "2.0.0"),
        ("Update docs", "", "1.2.4"),
    ],
)
def test_release_plan(monkeypatch, tmp_path, release_modules, subject, body, expected):
    release, _ = release_modules
    sha = "a" * 40
    responses = {
        ("rev-parse", "--is-shallow-repository"): "false",
        ("rev-parse", "HEAD"): sha,
        ("show", "HEAD:pyproject.toml"): '[project]\nversion = "0.1.0"',
        ("tag", "--merged", "HEAD", "--list", "v*"): "v1.2.3\nv1.1.0\nv1.3.0-rc.1",
        ("tag", "--list", f"v{expected}"): "",
        (
            "log",
            "--no-merges",
            "--format=%H%x00%s%x00%b%x00",
            "v1.2.3..HEAD",
        ): f"{sha}\0{subject}\0{body}\0",
        ("log", "--no-merges", "--format=%H%x00%s%x00%b%x00", "v1.1.0..v1.2.3"): "",
        ("log", "--no-merges", "--format=%H%x00%s%x00%b%x00", "v1.1.0"): "",
    }
    monkeypatch.setattr(release, "git", lambda *args: responses[args])
    output = tmp_path / "release"
    release.plan(output, None)
    assert json.loads((output / "plan.json").read_text()) == {"version": expected, "commit": sha}
    assert f"## v{expected}" in (output / "CHANGELOG.md").read_text()
    assert "## v1.2.3" in (output / "CHANGELOG.md").read_text()
    assert sha[:12] in (output / "release-notes.md").read_text()
    with pytest.raises(ValueError, match="expected"):
        release.plan(tmp_path / "bad-tag", "v99.0.0")


def test_release_metadata_rejects_tampering(tmp_path, release_modules):
    release, _ = release_modules
    version = "1.2.3"
    stem = f"municipal_idea_finder-{version}"
    metadata = f"Name: municipal-idea-finder\nVersion: {version}\n".encode()
    with zipfile.ZipFile(tmp_path / f"{stem}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", metadata)
    with tarfile.open(tmp_path / f"{stem}.tar.gz", "w:gz") as archive:
        info = tarfile.TarInfo(f"{stem}/PKG-INFO")
        info.size = len(metadata)
        archive.addfile(info, BytesIO(metadata))
    (tmp_path / "plan.json").write_text(json.dumps({"version": version, "commit": "a" * 40}))
    (tmp_path / f"idea-finder-{version}.tar.gz").write_bytes(b"archive")
    (tmp_path / "sbom.cdx.json").write_text('{"bomFormat":"CycloneDX","components":[{}]}')
    (tmp_path / "CHANGELOG.md").write_text("changelog")
    notes = tmp_path / "release-notes.md"
    notes.write_text("notes")
    release.attest(tmp_path, "sha256:" + "a" * 64, "local")
    release.validate(tmp_path)
    notes.write_text("tampered")
    with pytest.raises(ValueError, match="provenance disagrees"):
        release.validate(tmp_path)


def test_stage_and_rollback_in_git(tmp_path, monkeypatch, release_modules):
    _, gitops = release_modules
    original = (RELEASE.parents[1] / gitops.VALUES).read_text()
    monkeypatch.chdir(tmp_path)
    git = gitops.git
    git("init", "-q", "-b", "staging")
    git("config", "user.name", "Release test")
    git("config", "user.email", "release@example.invalid")
    path = Path(gitops.VALUES)
    path.parent.mkdir(parents=True)
    path.write_text(original)
    git("add", gitops.VALUES)
    git("commit", "-qm", "initial delivery values")
    previous = git("rev-parse", "HEAD")
    image = "ghcr.io/opentechil/idea-finder@sha256:" + "b" * 64
    provenance, bundle = tmp_path.parent / "provenance.json", tmp_path.parent / "bundle.json"
    provenance.write_text(json.dumps({"predicate": {"image": image}}))
    calls = []

    def verify(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, "cosign")

    real_run = subprocess.run

    def run(command, **kwargs):
        if command[0] == "cosign":
            return verify(command, **kwargs)
        return real_run(command, **kwargs)

    with monkeypatch.context() as stub:
        stub.setattr(gitops.subprocess, "run", run)
        with pytest.raises(subprocess.CalledProcessError):
            gitops.stage(previous, provenance, bundle, True)
        assert git("rev-parse", "HEAD") == previous
        gitops.stage(previous, provenance, bundle, False)
        assert path.read_text() == original
        gitops.stage(previous, provenance, bundle, True)
    assert calls[-1][-1] == image
    assert gitops.SIGNER in calls[-1]
    failed = git("rev-parse", "HEAD")
    assert image in path.read_text()
    with pytest.raises(ValueError, match="expected full SHA"):
        gitops.rollback(previous, True)
    gitops.rollback(failed, False)
    assert git("rev-parse", "HEAD") == failed
    gitops.rollback(failed, True)
    assert git("rev-parse", "HEAD^") == failed
    assert path.read_text() == original
    assert not git("status", "--porcelain")
    with pytest.raises(ValueError, match="image-only"):
        gitops.rollback(git("rev-parse", "HEAD"), True)


def test_publication_requires_bootstrap_tag_at_exact_commit(monkeypatch, tmp_path, release_modules):
    release, _ = release_modules
    sha = "a" * 40
    responses = {
        ("rev-parse", "--is-shallow-repository"): "false",
        ("rev-parse", "HEAD"): sha,
        ("show", "HEAD:pyproject.toml"): '[project]\nversion = "0.1.0"',
        ("tag", "--merged", "HEAD", "--list", "v*"): "v0.1.0",
        ("log", "--no-merges", "--format=%H%x00%s%x00%b%x00", "HEAD"): f"{sha}\0Initial\0\0",
        ("rev-parse", "refs/tags/v0.1.0^{commit}"): "b" * 40,
    }
    monkeypatch.setattr(release, "git", lambda *args: responses[args])
    output = tmp_path / "release"
    with pytest.raises(ValueError, match=f"expected v0.1.0 pointing at {sha}"):
        release.plan(output, "v0.1.0")
    assert not output.exists()
    responses[("rev-parse", "refs/tags/v0.1.0^{commit}")] = sha
    release.plan(output, "v0.1.0")
    assert json.loads((output / "plan.json").read_text())["version"] == "0.1.0"
