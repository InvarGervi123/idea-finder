# Release engineering

## Version and release notes

The first release uses the stable version in `pyproject.toml` (currently
`0.1.0`). Later versions derive from the highest reachable stable SemVer tag
and the commits since that tag. A Conventional Commit with `!` or a
`BREAKING CHANGE:` footer bumps major. `feat:` bumps minor. Fixes,
performance changes, reverts and other changes bump patch. Merge commits are
excluded. Use full Git history and tags. The planner produces release notes
for the proposed version and a cumulative changelog for stable tags. The
working tree's package version stays available for normal development.
The build sets the proposed version in a temporary Git snapshot used for both
Python and container packaging.

## Dry run

The GitHub Actions dry-run job has read-only permissions and runs on relevant
branch pushes in the public repository. A manual dispatch with the tag input
blank runs the same checks. The job builds and validates its bundle on the
runner and writes release notes to the job summary.

Run the equivalent locally with Python 3.11+, an amd64 Docker host and the
existing Trivy image. The output directory must start absent.

```bash
set -euo pipefail
python -m pip install -r infra/release/requirements.txt
out=$(mktemp -d)/bundle
python infra/release/release.py plan "$out"
image=$(infra/release/build.sh "$out")
python infra/release/release.py attest "$out" "$image" local
python infra/release/release.py validate "$out"
(cd "$out" && sha256sum -c SHA256SUMS)
```

Build validation checks the wheel and sdist metadata, installed container
version and HTTP health. Trivy inventories the saved image in CycloneDX
format. The provenance uses an in-toto Statement v1 envelope with a
project-specific predicate that records source commit, repository, version,
build invocation and the container identifier. Subjects bind the image,
Python distributions, image archive, SBOM, plan, release notes and changelog
to their SHA-256 digests. The dry run uses the local image config ID. Signed
releases use the GHCR manifest digest and validate its config against the image
that passed the build checks.

## Publication

Publication is a separate, manual dispatch on protected `main` in the public
OpenTechIL repository. The input is an existing stable tag for the selected
commit and must match the computed version. The job requires successful push
CI for that exact commit. Configure tag protection and allow the workflow token
to write the public repository-linked GHCR package before the first release.
The workflow uses standard GitHub-hosted runners and public package storage.
No external paid service is needed.

The workflow serializes publication, rejects an existing release or versioned
image, attempts a uniquely named candidate push, signs and verifies its
digest with GitHub OIDC and Sigstore, and signs the provenance. The release
assets first go to a draft. The workflow then adds the versioned registry
tag, checks that it resolves to the signed digest, and publishes the draft.
If publication stops partway through, inspect the draft, candidate and
versioned image. An operator can complete a verified draft or remove the
partial publication explicitly before retrying. Keep the digest and signing
material available for any version needed for rollback.

Download and verify the release assets with Cosign 3.1.5 or newer and the
release script from a trusted checkout.

```bash
identity=https://github.com/OpenTechIL/idea-finder/.github/workflows/release.yml@refs/heads/main
issuer=https://token.actions.githubusercontent.com
cosign verify-blob --certificate-identity "$identity" --certificate-oidc-issuer "$issuer" \
  --bundle provenance.sigstore.json provenance.json
python /path/to/trusted/checkout/infra/release/release.py validate .
image=$(jq -er '.predicate.image' provenance.json)
cosign verify --certificate-identity "$identity" --certificate-oidc-issuer "$issuer" "$image"
```

## Argo CD deployment and rollback

Run the helper from a clean `staging` worktree using the tool from a trusted
checkout. Fetch the staging ref and ensure the local worktree matches its
head. Pass the full SHA explicitly. Staging checks the artifact provenance
signature and the GHCR image signature against the pinned GitHub workflow
identity. The dry run prints the proposed app configuration. Add `--apply`
to create the staging commit, then push it normally to the existing GitOps
remote. The chart deploys the verified digest with `IfNotPresent`.

```bash
helper=/path/to/trusted/checkout/infra/release/gitops.py
python "$helper" stage "$expected_staging_sha" /path/to/provenance.json \
  /path/to/provenance.sigstore.json --apply
```

If that image must be rolled back, fetch staging again. The failed deployment
commit must still be its exact head. The helper verifies that the commit
changed only the app image block and restores its parent's image and pull
policy in a new commit. Omit `--apply` to preview.

```bash
python "$helper" rollback "$failed_staging_sha" --apply
```

Push the rollback commit normally to staging. Argo CD runs the existing
PostSync hook for the new revision. Use the existing `promote.sh` and its
exact-revision gate for production-like delivery. If staging validation fails,
production stays on its last accepted commit. If staging advanced beyond the
failed deployment, review and create a separate image update against the new
head. This procedure preserves Git history and persistent volumes. Handle
database compatibility and recovery through the existing backup and restore
runbooks.

## Scope

Versioned images target Linux amd64. Dependency ranges and OS security
updates can vary between builds. Provenance records individual outputs
without claiming byte-for-byte reproducibility or a SLSA level. Local
rollback tests use a disposable Git repository and stub the signature checks.
The hosted dry run uses unsigned local artifacts. Real OIDC signing, GHCR
publication, GitHub Release publication and Argo CD rollout of a signed
release require a future authorized release.
