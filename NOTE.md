# NOTE

記錄正在進行及最近完成的開發事項，供進度掌握與接續開發之用。隨開發進程即時滾動更新，主動淘汰過時資訊，不作永久流水帳；歷史由 Git 保存。未來規劃見 [ROADMAP.md](ROADMAP.md)，維護方式見 [Development workflow](docs/development-workflow.md)。

## In Progress

- Codex Status: full uncached race passed outside E2E (85cb6d5b-4c9a-4e1a-a5b9-a49dea1fb08e); E2E build timeout followed by two runs reproducing both status HTTP timeouts (5c0a2c88-1409-4cf8-a8fd-310317e96feb and b8185308-bbde-4c7c-b5fa-a653da1dfd23). Baseline holds Bridge.mu across cmd.Start; causal attribution pending. CS1/CS2 baseline fixture passed race x3 (336b270c-c5a3-4546-a63a-bdab52d25b62, exit 0, package 1.543s, wall 18m59s); CS3/CS4 first two race batches passed on macOS (7eb4a2e4-01d9-40f9-84c8-9dfc4e6d4632, 0166408e-5ca2-42d0-abe7-5e203f91e20a); portable block/fail initialization cleanup and uncached full macOS package race passed (ad982bc3-2553-4664-abbd-6617dc6129d0, 1.926s); CS3/CS4 locally accepted, CS5 root/native-prefix targeted E2E passed (25c5d4da-679d-48f6-8c7d-7edca0e56151, 434.116s); gated HTTP fixture passed race x3 (00dff86c-1bd0-4edb-b7f4-d05e1b365887); CS5 scoped local acceptance complete; CS6 scoped macOS acceptance complete via split uncached regression; synchronous codexState capability probe remains separate risk (unbounded CombinedOutput on request path, no context, repeated process per request); Linux/Windows runtime acceptance pending; see [design](docs/codex-status-startup-isolation.md). No timeout increase.

- M5.4c locally accepted: C1–C5 combined lifecycle fault injection passed specialist race x3 (27b727f1-a113-4b32-a7b7-dbc5c77d111c, exit 0, package 5.560s). See design acceptance matrix and coverage limits. M5.4d scoped local acceptance complete via split uncached regression.
- M5.4a locally accepted: ensureRouter/ensureRouterLocked separate physical reader installation from logical admission under the factory mutex. Real child restart with saturated manager slots, repeated/concurrent installation and preservation specialist race x3 passed (79272819-7874-47d2-9c39-cf6b6ec2e021); uncached full mcpclient race passed (81702889-1fae-42ef-8cf9-d5f7e3b4be89). Dispatcher owns a cancelable context; eager callbacks no longer use logical Connect. Public runtime and experimental constructors may have external callers. M5.4b locally accepted: mode-specific owner validation before admission/installation; canceled/deadline errors preserved, noncancelable contexts rejected. Shared interface and serialized mode unchanged. Specialist race x3 (4828954e-7439-4170-a675-d9093dc7b82c) and uncached four-package race (5458832b-50e3-4cb1-8a01-b4a3061e658b) passed. External multiplexed callers must cancel or Close; never-canceled owners remain caller responsibility. No commit or restart.

- M5.4 scoped local acceptance: shared logical admission, owner-context reclamation, single reader, 16 MiB wire/response bounds, owner cancellation, retired initialize (including retirement during shim), structured Error Data and physical oversized child frame fixtures. Full repository race passed (09ad6957-120e-4cca-845e-ed3910646799, exit 0; other packages cached from prior run). Localproxy TestMain isolates inherited LOG_LEVEL/LOG_FORMAT; baseline validation unchanged. Response Limit test timed out once (5.51s), isolated unchanged race x3 passed (3.92/4.62/3.32s); load-sensitive flake suspected, root cause unproven. No timeout increase. Remaining gates: cancelable but never-canceled abandoned handles, transient allocations, live shim failure/retirement ordering and hosted preservation/oversize acceptance; see design. No commit or restart.

- TODO M5.3 Legacy Multi-session Negotiation: deferred at user request after blocked implementation attempt. Review legacy initialization ownership, initialized notification session binding, missing session IDs, and mixed self-contained/legacy compatibility. Implementation and regression acceptance remain pending; do not treat as production-ready.

- Message-driven STDIO: M5.1 scoped local acceptance complete: exclusive raw ownership, exact child-loss generation fencing, pre-reader configuration, and bounded local notification logger shutdown. Five diagnostic rounds plus 30 repeat rounds passed (105 primary cases); full mcpclient race binary and runtimeconfig/dispatcher joint race passed, execution e41586a5-c62f-421d-b941-f24d60d75a96 exit 0. Earlier intermittent idle timeout not reproduced; resource contention suspected, not proven. Keep three bounded method-only diagnostic counters; no timeout increase. General child lifecycle synchronous logging remains a separate production gate. M5.2 fail-closed runtime cancellation implemented; six specialist race tests x five passed (662f8ed8-afee-4956-84aa-9524d9d68010). Dispatcher ACK regression and joint race passed (9070ef34-f9d8-4a8c-9588-240bd3837ebf, exit 0); M5.2 local fail-closed accepted; upstream target incarnation contract and hosted acceptance remain open; serialized default unchanged. No commit or restart. See [design](docs/message-driven-stdio-design.md).

- Upstream v0.0.23 (72a7169): isolated worktree sync/upstream-v0.0.23, merge uncommitted. Full Go regression passed after removing inherited LOG_LEVEL/LOG_FORMAT; five CLI cross-builds passed. Six core packages passed uncached race tests. Fork release workflow separates merge and publish, builds archives before pushing master, and resumes from an existing compatible tag. Local state and Homebrew script tests passed; final state tests cover divergent or absent local tags and draft/prerelease rejection. Publication is restricted to louisje/tunnel-client master; remote tags are authoritative and never force-updated; hosted workflow and cross-platform runtime acceptance remain unverified. No push, release or service restart.

## Recently Completed

- Response timeout warning（`62e43a6`）：兩端相關測試通過；初版正式服務已重啟，基本功能驗測正常。未刻意觸發上游逾時，正式預警時序尚未實機驗證。詳見 [預警協定](docs/response-timeout-warning.md)。

- v0.0.23 published at 39588b9; fork release and binary build passed. Upstream release catalog check failed and Homebrew runner was cancelled before steps. Local follow-up restricts upstream jobs and adds optional scoped push token with fail-closed fallback; hosted verification and token configuration remain pending.

- Split fork publication into read-only prepare and isolated publish jobs; local bundle validation and fallback tests passed. Configure master-only upstream-sync environment and validate hosted workflow before enabling PAT.

- M2 recovery: 39/39 targeted race test passes, including real io.Pipe cancellation and isolated generation replacement. Initialization barrier and production lifecycle wiring remain open. Evidence: /tmp/tunnel-m2-recovery.log and .status.

- M2 initialization checkpoint: per-generation initialization barrier, generation-scoped childLost and existing cancellation-connect interface implemented in isolated adapter. Targeted multiplexed + serialized race regression passed three rounds; /tmp/tunnel-m2-barrier.log and .status. Production factory/callback integration, shim compatibility and dispatcher end-to-end tests remain open.

- M2 factory/compatibility: source changes recovered; added isolated physical restart and initialized shim/repeated initialize tests. Full go test ./... still linking; new tests not yet run. No production wiring or restart.

- M2: combined race regression passed (mcpclient, dispatcher, dispatcher/internal); actual Processor cancellation integration passed three race runs. Router failure recovery and same-session initialize cache restriction implemented. Cross-generation delayed cancellation and distinct-session initialization compatibility remain open; experimental transport not production-selected.

- M2 recovery checkpoint: physical child kill and router cancellation restart tests passed; generation replacement cancellation fence implemented and verified. Combined race regression exit 0. Fence intentionally disables valid cancellation after restart as well; trusted incarnation metadata and legacy multi-session negotiation remain outstanding.

- Control-plane contract audit: no documented cancellation target incarnation in client wire metadata. Proposed bounded lifetime ID history to selectively permit unambiguous cancellation after recovery without upstream changes; not implemented. Server implementation not inspected.

- M2 History: replaced blanket cancellation fence with bounded manager-lifetime identity history (65536 entries, no eviction). Dedicated race tests passed three runs after correcting SDK numeric ID fixture. Fresh cancellation after generation replacement verified; process restart and legacy multi-session contracts remain open.

- M2 final review: fixed-size digest history keys, Processor reused-ID cancellation integration test added; process restart boundary remains unresolved. Joint race regression passed (mcpclient, dispatcher, dispatcher/internal).

- M2 conditionally accepted; M3 notification routing started. M5 gates: process-restart cancellation identity and legacy multi-session negotiation.

- M3: initial joint and ordering race regressions passed. Local method-only log consumer, exact allowlist, ACK rollback, ordering/overload/redaction tests added. Joint regression passed. Queued-warning guard and consumer shutdown join implemented; consumer lifecycle (10 runs), cancellation gate and Processor cancellation (20 runs each), and final joint race regression passed. M3 isolated acceptance complete; M4 next. Safe M6 status schema remains open.

- M4: opt-in runtime wiring and eager STDIO reader lifecycle implemented; default serialized unchanged. Lifecycle race tests passed three rounds. Observation generation binding, out-of-order/late responses, list_changed and write failure tested; nil receiver deadlock and pending cleanup race fixed. Final 60 specialist checks and runtimeconfig/mcpclient/dispatcher joint race suite passed (exit 0). M4 local integration accepted; full repository and hosted M5 acceptance remain open.

## Final local split regression

Uncached repository race ed77e1f9-3521-4341-94fc-6cd24223fb28 exited 1: E2E build timeout, five mcpclient and three oauth failures; all other packages passed. After all residual build/link processes naturally exited, sequential uncached retest d2f8edba-b316-47a1-b1a7-32a9fb72742c exited 0: five mcpclient tests (4.262s), three oauth tests (1.194s), complete E2E (174.067s). No code or timeout changes between runs. Scoped macOS acceptance uses combined evidence, not a single clean repository run; underlying toolchain delay remains unproven. E2E timeout can orphan build children; bounded build lifecycle and reaping remain follow-up.

## Environment transfer checkpoint

Development remains open. Resume with M5.1 general child lifecycle logging isolation: audit synchronous sinks, start/exit/restart ordering, generation callbacks and waitForExit before implementation. Preserve serialized default, experimental opt-in, M5.3 deferral and all remaining production gates in ROADMAP.md. CS6/M5.4d scoped macOS split regression accepted; repeat platform acceptance in the new environment. No production restart or release tag at this checkpoint.
