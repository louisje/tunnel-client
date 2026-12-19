# Codex capability probe isolation (CP1–CP6)

Design only; no production code changes. Mainline acceptance baseline 7806f40. Separate from M5.3 and CS startup lock work. Implementation belongs to `feature/codex-capability-probe` (CP1–CP6), not a prerequisite for M5/M6 development or scoped acceptance. Existing production safety gates remain unchanged. Maintain branch-specific implementation progress and reconcile with latest master before integration; no additional worktree.

## Baseline and ownership

GET status calls Warmup, Snapshot, then codexState. Account, auth and Starting short-circuit; otherwise literal codex LookPath and app-server --help CombinedOutput run synchronously before LastError/Ready. No context, bound, cache or single-flight. Warmup creates a waiter goroutine per call even though EnsureStarted serializes actual startup. Frontend recognizes existing state strings; preserve HTTP 200/405/503 and root/prefix routes.

Bridge owns a per-instance capability cache and lifecycle context, separate short mutex from Bridge.mu. Status reads immutable value snapshot and requests refresh only when needed; no filesystem, subprocess, logger sink or waiting on HTTP path. Reserve under lock before spawning one worker; no queued requests or per-request waiters. No lock across start, wait, output or cancellation. Coalesce Warmup separately using one reserved asynchronous waiter; preserve explicit EnsureStarted callers and existing retry behavior. Fx startup and status share reservation. No periodic timer: demand-driven refresh. Stop closes admission, cancels owned work and joins startup/probe/warmup within caller deadline; timeout returns error, later Stop can join outstanding cleanup. No success while owned child or cleanup outstanding.

## Proposed cache contract

One entry per Bridge/config identity; immutable configuration, monotonic expiry; no global cache. Internal result unknown/supported/missing/unsupported plus bounded reason enum, checked time, expiry, refreshing. Initial unknown. Proposed defaults (review before implementation): 2s execution budget, 1s pipe cleanup WaitDelay, 60s positive TTL, 15s definitive negative TTL, 5s transient retry; 16 KiB combined capture ceiling. No raw output in status/logs. Expired results become unknown rather than asserting stale negative; refresh in flight does not extend TTL. No request cancellation of shared refresh. Publish only current reservation and not stopped; release slot only after cleanup, even on timeout. Successful protocol initialization is stronger evidence than help; never let probe override live Ready/account/auth. No new public state enum required: unknown maps to existing error if LastError present, otherwise not_ready; optionally additive capability metadata deferred until consumer contract reviewed. Preserve account/auth/starting priority, then Ready, fresh definitive missing/unsupported, LastError, not_ready. This deliberately corrects prior Ready masking. UI tests cover all existing states.

## Command compatibility

Inspect defaultCommandConfig: CMD/ARGS/CWD, explicit COMMAND uses zsh -lc, missing direct executable falls back to zsh -lc. Preserve source intent in private config rather than reverse parsing Snapshot or shell text. For direct known Codex CLI with canonical app-server args, resolve configured executable in worker and use app-server --help, same CWD/environment; no literal codex fallback. Custom args, opaque shell commands, wrappers or ambiguous executable semantics: do not append --help or execute arbitrary shell twice; capability unknown until real bridge evidence. Missing direct executable is definitive only when actual launch policy has no fallback; shell fallback failure alone is not missing. Explicit recognized unknown app-server diagnostic may establish unsupported; generic nonzero, permission, timeout, output overflow, missing shell, or ambiguous diagnostic stays unknown. Test supported configuration matrix, including Windows and spaces. No change to actual app-server launch semantics.

## Bounded process runner

Use lifecycle-derived deadline, exec.CommandContext and WaitDelay; shared synchronized capped writer drains/discards excess and signals cancellation once, no unbounded CombinedOutput. One owner starts and calls Wait exactly once after successful Start. Deadline includes lookup/start; OS Start/LookPath can themselves stall, so deadline is cooperative, not a hard OS guarantee; retain reservation until owner returns. Cancel/kill process tree via platform-specific containment: Unix process group, Windows Job Object with race-free assignment or explicitly reject unsupported containment; do not claim descendant cleanup from direct Process.Kill alone. Verify inherited pipe cleanup and late-start cancellation; no unsafe PID reuse kill after ownership lost. If containment cannot be guaranteed, retain platform gate. Never wait under Bridge.mu. No raw stderr, command secrets or arbitrary output in diagnostics. Probe logging must not block HTTP or cleanup.

## Stages and acceptance matrix

| Stage | Implementation scope | Acceptance |
| --- | --- | --- |
| CP1 | characterize and inject runner/clock/start barriers | baseline blocked status reproduced deterministically; existing root/prefix and state tests |
| CP2 | cache, single-flight, pure state derivation | 100 concurrent requests, one worker, cold/expiry/negative/transient TTL, fake clock, stale completion, request cancellation independence |
| CP3 | command intent and bounded runner | canonical/custom/shell/fallback/CWD matrix; success, missing, explicit unsupported, generic failure, overflow, timeout, inherited pipes, exactly-once Wait |
| CP4 | Bridge lifecycle and Warmup coalescing | Stop during reservation/start/run/publish, repeated Stop, canceled Stop then join, no post-stop work, one warmup waiter, no lock-held I/O |
| CP5 | HTTP and frontend compatibility | blocked probe root/native prefix returns without release; 405/503, existing state labels, Ready precedence, unknown fallback, no secrets, real Fx lifecycle |
| CP6 | regression and platform acceptance | specialist race x3, full package race, frontend tests/build if changed, sequential repository race and E2E; Linux ARM64 then macOS/Windows runtime gates |

Use deterministic barriers and fake clocks; no arbitrary sleeps or increased existing test deadlines. Keep serialized default, experimental opt-in, hosted acceptance and all residual production gates; no M5.3 resumption. CP1 starts only after design review.
