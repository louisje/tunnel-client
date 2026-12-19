# Codex Status startup isolation

Baseline f1c38f4 holds Bridge.mu across cmd.Start while Snapshot takes RLock. Warmup is asynchronous. This permits status requests to block on OS process startup; actual E2E timeout cause remains unproven. Both root and native-prefix full/direct status requests failed twice at the unchanged five-second HTTP deadline. No direct changes to adminui, codexappserver or E2E in M5 before this work.

## Plan

- CS1: portable controlled start barrier, test-only injection seam with unchanged default behavior.
- CS2: characterize Snapshot blocking while startup holds the lock; release barrier and join startup and snapshot. Convert characterization to nonblocking acceptance in CS3.
- CS3: reserve/start/publish; move OS startup outside state lock, preserve single startup ownership and readiness ordering.
- CS4: Stop during startup, deadline, failure, stale exit and eventual child reaping; never report successful stop with outstanding startup cleanup.
- CS5: HTTP status during gated startup returns Starting without waiting; root and native prefix integration.
- CS6: race and E2E regression, documentation and platform acceptance. No timeout increase.

Use explicit barriers, bounded waits and cleanup. A synthetic gate demonstrates the lock dependency, not the cause of the historical E2E failure. Existing Linux lifecycle tests remain required. M5.3 deferred; M5.4d scoped local acceptance complete. No production restart.

## Evidence

CS1/CS2 baseline fixture passed race x3 (336b270c-c5a3-4546-a63a-bdab52d25b62). TryRLock established exclusive lock ownership; snapshot goroutine scheduling was not independently proven before release. Successful path joins both operations; failure path releases barrier. Build wall 18m59s versus package 1.543s. Diagnostic 1503137e-49f7-4e5b-bf82-5d9b6ab68a4b showed Go wait4, linker PID 21221 with 0.89s CPU over 2m36s, swapout 1018/1335 pages per interval; fs_usage required root. Linker internal cause unknown. No timeout increase. CS3/CS4 subsequently implemented.

CS3/CS4: OS start outside state lock, shutdown recheck before publish, late child killed and waited by startup owner, Stop waits both child and startup completion within caller context. Initial macOS race batches passed x3; Linux-only initialization fixtures not executed. Portable block/fail child fixtures added; uncached full macOS package race passed (ad982bc3-2553-4664-abbd-6617dc6129d0, 1.926s). CS3/CS4 locally accepted. Linux ARM64 runtime acceptance complete via split regression; Windows runtime acceptance remains open. CS5 subsequently accepted as recorded below.

CS5 targeted E2E passed both root/native-prefix (25c5d4da-679d-48f6-8c7d-7edca0e56151, 434.116s). Historical causal attribution remains unproven. Added constructor-injected starter and actual status handler fixture with root and synthetic StripPrefix routing; production prefix covered by E2E. Non-starting codexState synchronous capability probe remains a separate blocking risk. Gated fixture race x3 passed (00dff86c-1bd0-4edb-b7f4-d05e1b365887; adminui 1.254s, codexappserver 2.837s). CS5 scoped local acceptance complete. CS6 scoped macOS acceptance complete.

## Separate capability probe risk

When account/auth/starting early returns do not apply, codexState invokes exec.LookPath and exec.Command(...).CombinedOutput synchronously on every status request. No request context, deadline, output bound or single-flight cache; probe uses literal codex rather than configured bridge command. A slow probe can outlive HTTP client cancellation. Historical E2E cause remains unproven. Follow-up: asynchronous bounded single-flight capability discovery with cached snapshot, explicit unknown state policy, configured-command compatibility, cancellation/reaping and deterministic blocked-probe HTTP tests. No probe behavior change in CS6.

## Final local split regression

Uncached repository race ed77e1f9-3521-4341-94fc-6cd24223fb28 exited 1: E2E build timeout, five mcpclient and three oauth failures; all other packages passed. After all residual build/link processes naturally exited, sequential uncached retest d2f8edba-b316-47a1-b1a7-32a9fb72742c exited 0: five mcpclient tests (4.262s), three oauth tests (1.194s), complete E2E (174.067s). No code or timeout changes between runs. Scoped macOS acceptance uses combined evidence, not a single clean repository run; underlying toolchain delay remains unproven. E2E timeout can orphan build children; bounded build lifecycle and reaping remain follow-up.

## Linux ARM64 split regression acceptance

Linux ARM64 (Go 1.27.5): CS6 codexappserver/adminui uncached race passed (2.117s/1.196s), Multiplexed race x3 passed (51.562s), and all non-E2E repository packages passed in e2a30ecb-59b4-44fe-bb40-7e23aa60a5e7. Initial E2E failed (119.362s, exit 1) on concurrent bytes.Buffer read/write in the stdio deadline fixture after asynchronous lifecycle logging; two other tests reported race detection without independently established causes. Reused exported testsupport/e2e.LockedBuffer and audited all four WithLogWriter callers; no production logger change. Sequential isolated retests passed (3.250s/1.084s/2.890s), followed by full uncached E2E race (49.385s), 8a0feed0-e823-44a8-a04f-a2795ad86b82 exit 0. Split local acceptance, not a single clean post-fix repository run. No timeout or skip changes. Hosted and Windows gates remain open.
