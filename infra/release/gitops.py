"""Make a release image update or rollback commit on the existing staging branch."""

import argparse
import json
import re
import subprocess
from pathlib import Path

from release import IMAGE, git

VALUES = "infra/kubernetes/chart/values-delivery.yaml"
APP = re.compile(r"(?m)^app:\n  image: ([^\n]+)\n  imagePullPolicy: (\w+)$")
ISSUER = "https://token.actions.githubusercontent.com"
SIGNER = "https://github.com/OpenTechIL/idea-finder/.github/workflows/release.yml@refs/heads/main"


def clean_staging(expected: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", expected) or git("rev-parse", "HEAD") != expected:
        raise ValueError("staging HEAD did not match the expected full SHA")
    if git("branch", "--show-current") != "staging" or git("status", "--porcelain"):
        raise ValueError("use a clean staging worktree")


def values(ref: str) -> str:
    return subprocess.check_output(["git", "show", f"{ref}:{VALUES}"], text=True)


def image_block(content: str) -> re.Match[str]:
    match = APP.search(content)
    if not match:
        raise ValueError("delivery values no longer have the expected app image block")
    return match


def commit_values(content: str, message: str, apply: bool) -> None:
    if not apply:
        print(image_block(content)[0])
        return
    path = Path(VALUES)
    original = path.read_bytes()
    path.write_text(content, encoding="utf-8")
    try:
        print(git("commit", "-m", message, "--", VALUES))
    except subprocess.CalledProcessError:
        path.write_bytes(original)
        raise


def stage(expected: str, provenance: Path, bundle: Path, apply: bool) -> None:
    clean_staging(expected)
    verification = ["--certificate-identity", SIGNER, "--certificate-oidc-issuer", ISSUER]
    subprocess.run(
        ["cosign", "verify-blob", *verification, "--bundle", str(bundle), str(provenance)],
        check=True,
        timeout=60,
        stdout=subprocess.DEVNULL,
    )
    image = json.loads(provenance.read_text())["predicate"]["image"]
    if not IMAGE.fullmatch(image):
        raise ValueError("expected signed OpenTechIL registry image digest")
    subprocess.run(
        ["cosign", "verify", *verification, image],
        check=True,
        timeout=60,
        stdout=subprocess.DEVNULL,
    )
    old = values("HEAD")
    app = image_block(old)
    new = old.replace(app[0], f"app:\n  image: {image}\n  imagePullPolicy: IfNotPresent", 1)
    if new == old:
        raise ValueError("image is already configured")
    commit_values(new, f"deploy: {image}", apply)


def rollback(expected: str, apply: bool) -> None:
    clean_staging(expected)
    sha, parent = git("rev-list", "--parents", "-n", "1", "HEAD").split()
    before, after = values(parent), values(sha)
    previous, current = image_block(before), image_block(after)
    if (
        git("diff", "--name-only", parent, sha) != VALUES
        or git("log", "-1", "--format=%s", sha) != f"deploy: {current[1]}"
        or current[2] != "IfNotPresent"
        or not IMAGE.fullmatch(current[1])
        or previous[1] == current[1]
        or before.replace(previous[0], current[0], 1) != after
    ):
        raise ValueError("HEAD is not an image-only release deployment")
    commit_values(before, f"rollback: restore app image before {sha}", apply)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for command in ("stage", "rollback"):
        sub = subs.add_parser(command)
        sub.add_argument("expected_staging_sha")
        sub.add_argument("--apply", action="store_true")
    subs.choices["stage"].add_argument("provenance", type=Path)
    subs.choices["stage"].add_argument("bundle", type=Path)
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.expected_staging_sha, args.provenance, args.bundle, args.apply)
    else:
        rollback(args.expected_staging_sha, args.apply)


if __name__ == "__main__":
    main()
