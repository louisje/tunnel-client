# Upstream synchronization — 2026-12-28

Status: integration merged as `359a234`, handoff at `dcc3e45`. Windows scoped native acceptance passed after test-only readiness and cleanup barrier fixes. See upstream-personal-use-closure.md for the final scope.
Scope: Tunnel Client master only. Terminal Toolkit is an unchanged cross-project E2E target. Modern MCP MM0–MM7 is deferred.

## Baseline and evidence

Local `7a18f9566eba59d36bb5cb223a2df3549e753ba5`; upstream `3d5bdb319bbb148c3fb0490b9a716c171ad14377`; merge base `72a71696e39463b60e1b9a9eb87fe98d75c3aec1`. Local 88 ahead / 14 behind. Local 429 changed paths (+45008/-411), upstream 79 (+3588/-379), 16 shared, 63 upstream-only. All 14 upstream commits have non-equivalent patch IDs per git cherry. Git 2.34.1 read-only three-argument merge-tree showed three textual conflict candidates; not a full ort merge or build. Refresh upstream and recheck before implementation.

| Commit | Change |
|---|---|
| 244b579 | Shard token/OpenAPI contract |
| 3f2f784 | Stable 0.0.23 manifest |
| f70a70f | 0.0.24-dev version |
| 08639c0 | 503 routing and Retry-After contract |
| 243c92a | Cloudflared metrics listener FD handoff |
| f29bad3 | Shared STDIO child handshake E2E and documentation |
| 053ab49 | HTTP/2 poll connection pool recovery |
| c56b2ff | Recovery test corrections |
| 31b3378 | Architecture, permissions, OAuth identity, Windows docs |
| fe5020a | Scoped TLS policy, transport, Doctor and config |
| 300c909 | TLS test corrections |
| 0696a53 | 401 backoff, restart wait and log sanitization |
| b3d4fd1 | Poller/Retry-After test corrections |
| 3d5bdb3 | Python runfiles encodings directory resolution |

## Conflict and semantic review

- cmd/client/run_command_test.go: retain encoding/json and crypto/tls imports and both test sets.
- e2e/runtime_artifacts_e2e_test.go: retain errors and encoding/pem imports and both test sets.
- pkg/runtimeconfig/config.go: preserve parent credential environment isolation and TLS resolution/validation; verify ordering before effective config record and digest.
- Review fxmodule/channel transport factory, config/file_config/profile, Doctor/run CLI, HTTP roundtripper/poller, cloudflared supervisor and STDIO E2E even when text merges cleanly. TLS settings must participate in effective config provenance, precedence and authority; preserve local profile precedence, MSYS2 resolution and safe diagnostics. Verify generated SBOM/version artifacts against actual merged source rather than blindly copying.
- Upstream shared-child handshake fixture is complementary, not a replacement for local physical initialize/generation contracts. No equivalent new multiplexed implementation identified in these 14 commits. HTTP poll recovery is distinct from MCP response deadlines.

## Integration decisions and verification

The refreshed refs matched the recorded baseline. The merge was started with
`git merge --no-commit --no-ff upstream/master`, retaining MERGE_HEAD at
`3d5bdb3`. Both test import sets were retained. The runtime config resolution
keeps parent credential isolation before TLS validation and the effective
configuration record. The merge remains uncommitted pending user approval.

Local profile precedence remains authoritative over environment values.
The effective MCP configuration record now includes TLS policy and source
information and checks consumer policy against its pinned record. Tests cover
default, global, scoped, profile and CLI policies and mutation rejection.
The upstream TLS precedence test was adjusted to match this contract.

The late-child startup test now resolves its helper executable before creating
the command, so missing codex/zsh does not leave an executable lookup error.
It passed ten consecutive runs. Full Go tests and targeted race tests passed,
as did the four isolated Terminal Toolkit E2E combinations. Current SBOM
and platform gates are recorded in NOTE.md. Native Windows and macOS
acceptance remains deferred. No production deployment was performed.

## Integration sequence and gates

US0 refresh refs and verify clean baseline (handoff docs may be the only pending changes; preserve them). US1 preserve full upstream ancestry, review routing contracts and release metadata. US2 verify listener ownership, Unix FD handoff, Windows fallback and runfiles. US3 verify HTTP/2 timeout, active upload, retired pool, late dial and cancellation. US4 verify 401 backoff/jitter, restart wait and redaction. US5 integrate TLS global/scoped minimums, warnings, Unix socket, proxy, mTLS, OAuth origin and configuration provenance. US6 retain serialized default, experimental multiplexed, physical initialize mode, repeated initialize identity, deadline propagation, cancellation, response preservation, generation restart, credential isolation and Windows process containment. Audit reserved mode metadata handling and proxy reattach ordering as existing follow-up risks; do not silently expand scope. US7 build/vet/full Go tests/race, targeted cross-project E2E, document evidence and deferred native platform gates. Preserve existing test timeouts and release evidence. No claim of Modern MCP conformance.

Use default execute timeout. No new branch/worktree or force push. Do not commit, push or restart production services without separate approval. Production NO-GO for this candidate; preserve current deployment. If Toolkit changes are needed, stop and request scope approval. Record actual merge strategy and results in NOTE/ROADMAP. Windows native build and vet passed at `dcc3e45`. Descendant readiness and shutdown deadline fixtures were stabilized, each passing 10 runs. Full mcpclient and targeted Windows tests passed. Historical acceptance scope is recorded in upstream-personal-use-closure.md. No production deployment was performed.
