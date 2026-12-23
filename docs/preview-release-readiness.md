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

The preview.2 clean build and isolated staging passed in P12.4. Keep the previous installation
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


## P12.5 local readiness and deferred CI

From a checkout containing the reviewed source, run
`bash scripts/check-preview-readiness.sh ARTIFACT_DIR FULL_COMMIT`.
The command verifies the local artifact against the specified Git commit and
lock files. It does not install, publish, query GitHub or authenticate the
publisher. Use a trusted source and artifact channel. A local PASS leaves
remote CI DEFERRED and publication NO-GO.

The last observed Toolkit CI #134 had six successful Linux/Windows jobs
and four queued macOS build/test jobs for Node 22 and 24. The last observed
Tunnel release #54 skipped all seven jobs. No Build binaries run was observed
for ea54db0. Its push trigger filters changes to cmd, pkg, go.mod, go.sum and
the workflow itself; the P12.4 changes were outside those paths. A skipped
release provides no build or test acceptance. These are recorded observations,
not a fresh CI query. Do not mark deferred jobs as passed.

Local preflight passed against the P12.4 artifacts and rejected an incorrect
source SHA. See [P12.5 evidence](evidence/p12-5/SHA256SUMS). Resume remote
verification when authorized and capacity permits. Release risk decisions,
publication and service activation remain pending. Production NO-GO.

## P12.6 operational acceptance

Use the [Preview operations runbook](preview-operations.md) after local
provenance verification and staging. The isolated smoke checks passed for
the staged candidates. Real service activation and rollback remain separate
release decisions. Remote CI stays DEFERRED and Production remains NO-GO.
See [P12.6 evidence](evidence/p12-6/SHA256SUMS).
