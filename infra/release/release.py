"""Plan and validate Idea Finder releases from Git history."""

import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

SEMVER = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
CONVENTIONAL = re.compile(r"^([a-z]+)(?:\([^)]+\))?(!)?: ")
IMAGE = re.compile(r"ghcr\.io/opentechil/idea-finder@sha256:[0-9a-f]{64}")
PREDICATE = "https://github.com/OpenTechIL/idea-finder/blob/main/infra/release/README.md"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def version(tag: str) -> tuple[int, ...]:
    match = SEMVER.fullmatch(tag)
    if not match:
        raise ValueError("expected stable SemVer tag vMAJOR.MINOR.PATCH")
    return tuple(map(int, match.groups()))


def history(revision: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    records = git("log", "--no-merges", "--format=%H%x00%s%x00%b%x00", revision)
    fields = records.split("\0")
    for sha, subject, body in zip(fields[0:-1:3], fields[1::3], fields[2::3], strict=True):
        match = CONVENTIONAL.match(subject)
        if (match and match[2]) or re.search(r"^BREAKING[ -]CHANGE: ", body, re.MULTILINE):
            section = "Breaking changes"
        elif match and match[1] == "feat":
            section = "Features"
        elif match and match[1] in {"fix", "perf", "revert"}:
            section = "Fixes"
        else:
            section = "Other changes"
        safe_subject = re.sub(r"([^\w\s-])", r"\\\1", subject)
        sections.setdefault(section, []).append(f"- {safe_subject} (`{sha.strip()[:12]}`)")
    return sections


def markdown(tag: str, sections: dict[str, list[str]]) -> str:
    result = [f"## {tag}"]
    for section in ("Breaking changes", "Features", "Fixes", "Other changes"):
        if section in sections:
            result.append(f"### {section}\n\n" + "\n".join(sections[section]))
    return "\n\n".join(result) + "\n"


def plan(output: Path, tag: str | None) -> None:
    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("release planning requires complete history and tags")
    sha = git("rev-parse", "HEAD")
    base_version = tomllib.loads(git("show", "HEAD:pyproject.toml"))["project"]["version"]
    tags = [
        ref
        for ref in git("tag", "--merged", "HEAD", "--list", "v*").splitlines()
        if SEMVER.fullmatch(ref) and ref != tag
    ]
    tags.sort(key=version, reverse=True)
    base = tags[0] if tags else None
    changes = history(f"{base}..HEAD" if base else "HEAD")
    if base:
        if not changes:
            raise ValueError("no release changes since previous tag")
        major, minor, patch = version(base)
        if "Breaking changes" in changes:
            next_tag = f"v{major + 1}.0.0"
        elif "Features" in changes:
            next_tag = f"v{major}.{minor + 1}.0"
        else:
            next_tag = f"v{major}.{minor}.{patch + 1}"
    else:
        next_tag = f"v{base_version}"
        version(next_tag)
    if tag and (tag != next_tag or git("rev-parse", f"refs/tags/{tag}^{{commit}}") != sha):
        raise ValueError(f"expected {next_tag} pointing at {sha}")
    if not tag and git("tag", "--list", next_tag):
        raise ValueError("next version is already tagged")
    notes = markdown(next_tag, changes)
    changelog = [notes]
    for index, previous in enumerate(tags):
        older = tags[index + 1] if index + 1 < len(tags) else None
        changelog.append(markdown(previous, history(f"{older}..{previous}" if older else previous)))
    output.mkdir()
    (output / "release-notes.md").write_text(notes, encoding="utf-8")
    (output / "CHANGELOG.md").write_text("# Changelog\n\n" + "\n".join(changelog), encoding="utf-8")
    (output / "plan.json").write_text(json.dumps({"version": next_tag[1:], "commit": sha}) + "\n")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package_version(path: Path) -> str:
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            (name,) = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
            metadata = archive.read(name)
    else:
        with tarfile.open(path) as archive:
            (name,) = (
                name
                for name in archive.getnames()
                if name.count("/") == 1 and name.endswith("/PKG-INFO")
            )
            file = archive.extractfile(name)
            if file is None:
                raise ValueError("missing sdist metadata")
            metadata = file.read()
    return BytesParser().parsebytes(metadata)["Version"]


def subjects(output: Path, release_version: str) -> list[dict]:
    stem = f"municipal_idea_finder-{release_version}"
    expected = [
        f"{stem}-py3-none-any.whl",
        f"{stem}.tar.gz",
        f"idea-finder-{release_version}.tar.gz",
        "sbom.cdx.json",
        "CHANGELOG.md",
        "release-notes.md",
        "plan.json",
    ]
    for name in expected[:2]:
        if package_version(output / name) != release_version:
            raise ValueError(f"package version mismatch in {name}")
    sbom = json.loads((output / "sbom.cdx.json").read_text())
    if sbom.get("bomFormat") != "CycloneDX" or not sbom.get("components"):
        raise ValueError("container SBOM has no CycloneDX components")
    return [{"name": name, "digest": {"sha256": digest(output / name)}} for name in expected]


def attest(output: Path, image: str, invocation: str) -> None:
    planned = json.loads((output / "plan.json").read_text())
    files = subjects(output, planned["version"])
    if not (IMAGE.fullmatch(image) or re.fullmatch(r"sha256:[0-9a-f]{64}", image)):
        raise ValueError("expected registry digest or local image ID")
    statement = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": files + [{"name": image, "digest": {"sha256": image.rsplit(":", 1)[1]}}],
        "predicateType": PREDICATE,
        "predicate": {
            **planned,
            "image": image,
            "invocation": invocation,
            "repository": "https://github.com/OpenTechIL/idea-finder",
        },
    }
    provenance = output / "provenance.json"
    provenance.write_text(json.dumps(statement, indent=2) + "\n")
    checksums = [f"{item['digest']['sha256']}  {item['name']}\n" for item in files]
    checksums.append(f"{digest(provenance)}  {provenance.name}\n")
    (output / "SHA256SUMS").write_text("".join(checksums))


def validate(output: Path) -> None:
    statement = json.loads((output / "provenance.json").read_text())
    planned = json.loads((output / "plan.json").read_text())
    predicate = statement["predicate"]
    image = predicate["image"]
    files = subjects(output, planned["version"])
    expected = files + [{"name": image, "digest": {"sha256": image.rsplit(":", 1)[1]}}]
    if (
        statement["predicateType"] != PREDICATE
        or statement["_type"] != "https://in-toto.io/Statement/v1"
        or any(predicate.get(key) != value for key, value in planned.items())
        or statement["subject"] != expected
    ):
        raise ValueError("release provenance disagrees with bundle")
    checksums = [f"{item['digest']['sha256']}  {item['name']}\n" for item in files]
    checksums.append(f"{digest(output / 'provenance.json')}  provenance.json\n")
    if (output / "SHA256SUMS").read_text() != "".join(checksums):
        raise ValueError("release checksums disagree with bundle")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("plan", "attest", "validate"):
        sub.add_parser(command).add_argument("output", type=Path)
    sub.choices["plan"].add_argument("--tag")
    sub.choices["attest"].add_argument("image")
    sub.choices["attest"].add_argument("invocation")
    args = parser.parse_args()
    if args.command == "plan":
        plan(args.output, args.tag)
    elif args.command == "attest":
        attest(args.output, args.image, args.invocation)
    else:
        validate(args.output)


if __name__ == "__main__":
    main()
