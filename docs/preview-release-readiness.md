# Local Preview candidate

The independent candidate version is `scripts/preview-version` (0.0.24-preview.2).
The stable source version and upstream release catalog remain unchanged.
From a clean Linux ARM64 checkout run
`bash scripts/build-local-preview.sh FULL_COMMIT OUTPUT_DIR`.
The script verifies the source identity and Go modules, builds with readonly
module resolution, checks the linked version and records the binary hash,
commit, tree, Go version and module lock hashes. It does not tag or publish.

The upstream release workflow is restricted to the upstream repository.
Fork publication requires a separately reviewed workflow and authorization.
P8 local fixtures contain uncommitted changes and are not release artifacts.
Production NO-GO. See NOTE.md for evidence and remaining risk decisions.

## P9 review

Build scripts export the reviewed Git commit to private staging so ignored
files cannot enter the build. Outputs are promoted only after verification.
Candidate manifests reject unexpected files and links. The manual draft job
requires the workflow revision, source and existing remote tag to agree and
uses the protected preview-release environment. Configure and verify that
environment and immutable tag rules before any release. No GitHub draft or
publication has been exercised. Local fixtures do not establish a clean
committed build; repeat the build after authorized commits.

## P12.3 isolated staging

After an authorized clean commit, build with
`bash scripts/build-local-preview.sh FULL_COMMIT NEW_ARTIFACT_DIR` on Linux ARM64.
Stage an independently reviewed artifact with
`bash scripts/stage-local-preview.sh ARTIFACT_DIR FULL_COMMIT NEW_INSTALL_DIR`.
The destination must be new and outside the checkout. Staging verifies the
source tree, module locks, version and checksums, and leaves the active binary,
profile and service untouched. Verify the source and artifact through a trusted
channel before staging; checksums establish consistency, not publisher identity.

The preview.2 build was tested as an uncommitted fixture. Clean release
artifacts must be rebuilt after authorization. Keep the previous installation
for rollback. Activation and any service restart require separate authorization.
Toolkit preview.4 is staged independently; protocol compatibility is covered
by the hosted acceptance evidence in [P12.3](evidence/p12-3/SHA256SUMS).
Production remains NO-GO.


## P12.4 clean acceptance

Clean source exports were built from Toolkit commit
0631ca025842216dc4449a57ae179b0a5b7d2d29 and Tunnel commit
beed5fdeb896c97df180ee9edb9b7299816edd1d. Provenance and SHA-256
checks passed for 0.7.1-preview.4 and 0.0.24-preview.2 respectively.
The subsequent evidence-only commits do not change these artifact identities.

Isolated directory selection exercised Toolkit preview.3 → preview.4 → preview.3
and Tunnel preview.1 → preview.2 → preview.1. Toolkit stdio initialize and
tools/list passed on both versions. The older Toolkit archive was checked
against its historical SHA-256 manifest; clean-commit provenance was unavailable
for that baseline. Tunnel smoke checked executable versions. No production
profile, service or installation was changed.

See [P12.4 evidence](evidence/p12-4/SHA256SUMS). Publication, activation and
remaining release gates require separate authorization. Production NO-GO.
