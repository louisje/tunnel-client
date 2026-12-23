# Local Preview candidate

The independent candidate version is `scripts/preview-version` (0.0.24-preview.1).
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
