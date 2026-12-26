# Release signing and trust policy (S0/S1 design)

Status: design only, 2026-12-26. Windows AMD64 W1–W4 scoped local acceptance is complete; this does not establish publisher trust. Production remains NO-GO. No official key, credential, signed release, published artifact, hosted endpoint or remote workflow was created or activated.

## Threat model and separation of roles

- Integrity is not authority: a SHA-256 or SBOM supplied with a package does not authenticate its publisher. Windows companion runner pinning protects consistency inside Toolkit, not the package's origin.
- Build provenance: validate the actual cryptographic attestation and bind allowed OIDC issuer, exact repository, immutable workflow identity/digest, ref, source commit and complete artifact subjects. A protected environment is an explicit release-policy requirement only when its identity can be verified from trusted evidence; do not trust an unchecked JSON field or claim GitHub proves an independent release approval.
- Release approval: separately authorize the exact immutable candidate/manifest/digest set through an independently provisioned release authority. Prefer existing Ed25519 grant/receipt, rotation and recovery contracts only where their signed statement semantics are proven to cover release approval. Do not repurpose unrelated runtime authority receipts as release authorization merely because signatures verify.
- Delivery/install: verify provenance and release approval under independently provisioned policy/root, verify archive and manifest/SBOM/runner hashes and expected scope, then extract, execute, install or write settings. On failure, no side effects, no unmanaged Windows fallback, no implicit key acceptance. Do not introduce global production defaults while policy is unapproved.

## Existing implementations and gaps

| Project | Reuse | Gap |
|---|---|---|
| Tunnel Client | `scripts/verify_release_provenance.sh` uses `gh attestation verify` then checks exact artifact subject set; `scripts/release_provenance_test.sh` exercises fake-gh contract. Existing `scripts/integratedartifactverify/main.go`, `scripts/external_artifact_authority.py` and authority lifecycle/rotation/final acceptance tests cover local verifier and caller-pinned authority. | Production verifier currently hard-codes upstream `openai/tunnel-client` and its release workflow. The user's fork is `louisje/tunnel-client`: an approved fork policy must explicitly pin its own issuer/repo/workflow/digest/ref, not widen or silently replace upstream trust. Real bundle and protected-environment evidence are unverified. |
| Terminal Toolkit | `scripts/preview-provenance.py` + tests, archive/source/lock checks, `src/runtime/windowsJobRunner.ts` and adapter tests (package-bound version/platform/protocol/digest). | Stable publish and Preview do not establish the same explicit release-sidecar publisher policy; add pre-install/package-level verification with exact tarball and manifest/runner subject coverage; preserve existing installation UX and fail-closed runner. |

The existing fake-gh and synthetic Ed25519 tests are mechanism evidence only. An offline authority signature can be verified using a separately provisioned trusted root and all required evidence. GitHub attestation verification depends on the actual trust material/verifier capabilities; absent validated offline bundle/certificate/trust material, do not claim offline GitHub identity verified.

## Proposed architecture (pending Louis's selection)

Recommendation: GitHub OIDC attestation for build identity + separate owner-controlled offline Ed25519 approval authority. Pin `louisje/tunnel-client` and `louisje/terminal-toolkit` only if explicitly approved, preserve upstream policy as distinct. Use protected workflows, exact repo/ref/commit/artifact scope. Verify approval binds the same immutable subjects and evidence digest; do not accept public key/verification policy sourced from the candidate itself. No new signature format until existing authority contracts are audited for this role.

The production root is independently managed and distributed out-of-band. Never store private keys in repo, candidate, chat or CI logs. Root fingerprint and policy generation are independently pinned by the verifier, revocation/expiry/rollback monotonicity and trusted time source defined; key rotation uses old+new authorization and recovery under a separate approved recovery trust path. A compromised or unavailable authority fails closed. A test key is not a formal root.

### Fixture-only policy proposal (not a production policy)

Versioned schema v1: `policyId`, `schemaVersion`, `attestation{issuer, repository, workflow, ref, sourceCommit, environmentPolicy}`, exact `artifacts[{name, platform, arch, sha256}]`, `offlineAuthority{rootKeyId, rootPublicKeySha256, generation, notBefore, notAfter, revokedAt}`. The expected root/policy comes from independent caller configuration, not the bundle. Validate strict field set, canonical serialization, lengths, duplicate keys, uniqueness and exact identity; first-generation fixture uses exact values only. No raw secret. Any future environment identity field must be proven signed or verified by a trusted provider; if unavailable, reject or defer that gate explicitly.

## Roadmap and acceptance

- S0 (complete design inventory): separate build provenance vs release authorization, pin owner/recovery decision unresolved; no formal signer/root or workflow changes.
- S1 local foundation: strict fixture-only policy schema; trusted verifier result boundary (only after actual verified signature, never treating arbitrary JSON as authenticated); bind exact artifact set, negative tests for wrong issuer/repo/workflow/ref/commit, wrong digest, missing/duplicate/extra subject and malformed/unknown schema, unknown or artifact-supplied key, expired/revoked/old generation, wrong rotation/replay, fail before extraction/execution/config writes. Reuse authority tests. No new cryptographic protocol; no production default changes.
- S2 release workflow integration: add distinct approved fork identity policy and Toolkit release provenance/sidecar verification; bind tarball, immutable manifest, runner, SBOM/archives. Verify actual bundles only after quota restoration and authorized non-publishing CI; existing cross-build is not native Windows acceptance. Do not trigger release workflow simply to test.
- S3 independent signer/root ceremony: owner chooses custody (offline owner-held root, hardware/KMS or other approved authority), out-of-band public pin distribution, trusted time, recovery/revocation/rotation approval, and formal release authority. No real key generation or external signer action before explicit approval; test only synthetic material.
- S4 actual trust/upgrade/rollback: use verified/signed prior and candidate native artifacts in an approved isolated environment, reject tampering, replay or untrusted rollback and prove no side effects. Real Windows WinSW service/SCM and actual signed release still independent gates.
- S5 Production evaluation: only after real signer trust, verified remote identity evidence and independent hosted/control-plane/deployment authorization. User-deferred macOS, Windows ARM64 and formal CI remain non-PASS and nonblocking per Louis's 12/25 decision; they are not waived proof of a signer. Jan 1 quota check is separate.

S0 code-read only; no new S1 fixture or live trust verification has been run. Prior local candidate passes remain scoped. Waiting for the owner's design choice before provisioning actual identity; safe synthetic contract work may proceed independently with no production trust pins.
