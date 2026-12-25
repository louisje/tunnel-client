# Message-driven multiplexed STDIO (fork proposal)

Status: M0–M4 local integration accepted (M2 conditional); M5 scoped local acceptance and repository race passed, production gates remain. Inspection baseline: Tunnel Client f1c38f4; Terminal Toolkit 0d27307. Production binaries and hosted concurrency are not yet verified.

## Motivation and scope

The dispatcher already has a bounded worker pool (default max_concurrent_requests=10). pkg/dispatcher/fxmodule.go wraps STDIO in NewStdioForwardingTransportWithOptions; pkg/mcpclient/serialized_forwarding_transport.go holds a capacity-one lifecycle slot from Connect through final response or retirement. Terminal Toolkit src/client.ts correlates pending socket requests by ID and src/transport/socket.ts dispatches frames asynchronously. The observed head-of-line blocking is consistent with the STDIO wrapper; M0 must reproduce it end to end.

Goals: concurrent independent requests over one child, out-of-order responses, and continuous reception of local notifications even with zero pending requests. No hosted protocol changes, no OpenAI dispatch of local events, no full server-initiated RPC support. HTTP/SSE and Harpoon remain unchanged.

## Proposed architecture

Add a separate multiplexed forwarding implementation in pkg/mcpclient, preserving the upstream serialized implementation and ForwardingTransport/ForwardingConnection interfaces where possible. Dispatcher workers use logical connections with per-request mailboxes; one physical reader per child generation runs from child readiness until shutdown, independent of Connect calls. Serialize frame writes only, not request lifetimes. Start the reader before the first request; verify SDK ownership and shutdown semantics in M0. Never let a slow mailbox or log sink block unrelated responses; bound queues, pending entries, frame sizes and diagnostic output. Define overload and failure policy before implementation.

Implemented opt-in configuration: mcp.stdio_forwarding_mode = serialized | multiplexed (default serialized); validate YAML/env/CLI/profile integration. No automatic fallback during active requests; switch modes only at a clean connection boundary. Existing max_concurrent_requests remains the dispatcher admission limit.

## Protocol and ownership

- Allocate unique downstream IDs per generation, map to original typed IDs and trusted logical request/session ownership; register before write, restore response ID before dispatcher validation. Never infer ownership from an original ID alone. Preserve opaque errors and metadata.
- Map progress tokens and cancellation/timeout-warning/ack IDs consistently. Verify trusted session identity for cancellation; ambiguous ownership fails closed. Preserve request context and deadline propagation. No replay of side-effecting calls.
- Retire individual requests on deadline/cancel; late responses cannot reach another request. Bound retirement state and handle races among write, response, cancel, close and restart. Logical Close must not close shared pipes. Physical failure completes all affected pending calls; generation fencing prevents stale reader/cleanup from touching new child.
- Preserve initialize guard, initialized shim, legacy and self-contained modern requests, protocol observation, response timing and child restart. Treat initialization as a lifecycle barrier; verify repeated initialize and session semantics before enabling concurrency.
- Route correlated notifications only to their owner. Uncorrelated notifications are never guessed or broadcast to hosted conversations. Existing server-initiated RPC support boundary remains unchanged; define explicit safe rejection behavior.
- Local unsolicited notifications use an explicit allowlisted namespace (proposed notifications/terminal-toolkit/*), no JSON-RPC id, no reply and no hosted dispatch. Initial sink is structured local logging with bounded/redacted payloads; no execution of message content. Unknown messages receive bounded diagnostics. Local broadcast means local consumers only, not all ChatGPT sessions. No durability or delivery guarantee in first version.
- Keep reader alive at zero pending requests; test idle-before-first-call, between calls and after final response. Local event reception must not depend on a worker, response deadline or hosted availability.

## Implementation and acceptance gates

M0: reproduce serialized blocking with isolated slow/fast requests; inspect Go SDK IOTransport, worker limits, actual profile/binary, hosted command/session metadata and notification contracts. Capture timestamps at poll, connect, write, child receive and response. Confirm whether hosted delivery adds another bottleneck. No production restart.

M1: isolated multiplexed transport, persistent reader, bounded mailboxes, unique IDs, out-of-order responses, concurrent writes and idle reception. Test duplicate numeric/string IDs across logical sessions, malformed/unknown responses, slow consumers and shutdown.

M2: deadline/cancel/late-response isolation, generation fencing, initialization barrier and child restart. Test races, cancellation before/during write, delivery failure, repeated initialization, legacy/modern compatibility and no leaks.

M3: progress and timeout notification routing; local unsolicited notification sink. Test zero pending requests, concurrent requests, no hosted post for local events, ambiguous ownership, redaction and bounded overload. Verify existing notification behavior and document any intentional compatibility limitations.

M4: opt-in configuration and dispatcher wiring, metrics/logs, documentation and serialized/HTTP/SSE/Harpoon regression. Preserve upstream files where practical; review diff against upstream and run full Go tests and race detector.

M5: isolated real Terminal Toolkit integration (slow execute plus fast read/systemInfo), multiple conversations, cancellation/deadline, restart, stress and idle event fixture. Hosted acceptance only with explicit authorization and separate test profile where possible. Verify actual deployed binary; no production restart or release without approval.

M6: Terminal Toolkit follow-up, after M3/M5 receiver contract is stable. Inspect Socket Server event broker and MCP SDK notification APIs; bridge background execution state changes to MCP client even outside a tool call. First event is execution completion/status (executionId, status, exitCode when applicable); schema/name remain proposals. Avoid output/secret leakage, duplicate subscriptions and unbounded buffers; test reconnect, multiple clients, idle delivery, and no hosted dispatch. PTY/system/custom events are later extensions, not first acceptance requirements.

## Open questions

SDK physical reader ownership and cancellation; trusted session identity and progress-token scope; initialization epochs across hosted sessions; notification compatibility and control-plane delivery; queue/backpressure policy and local log redaction. Resolve at the relevant gate; do not claim hosted support from local tests alone.

## M0 evidence

SDK v1.7.0 IOTransport.Connect creates a new ioConn; sharedConnectionTransport reuses the generation-specific instance. SDK Read mutates its queue, Write uses writeMu, and Close closes the physical pipes. Write context is checked before acquiring the mutex, not during the underlying write; M1/M2 must address blocked writes and shutdown. QueueListener attaches tunnel request ID and optional session ID to context; hosted session identity reliability remains unverified. Dispatcher notification forwarding posts against the active command ID, not an independent local event channel.

Real SDK in-memory baseline passed five runs: 100 ms fast Connect deadline expired while slow response withheld (100.9–166.5 ms observed); fast completion after release 0.117–1.646 ms. This establishes transport-level blocking, not hosted latency. Physical child/idle fixture passed three runs (exit 0): explicit Read receives pre-request notification, fast Connect times out during slow call, fast request succeeds after release. Production dispatcher does not maintain this idle reader. Race baseline passed three rounds; hosted behavior and deployed binary remain M5 gates.

## M1 prototype

The isolated multiplexedRouter owns one SDK connection and one reader, maps monotonically allocated string IDs to bounded pending entries and restores original IDs in a single-response mailbox. Idle notifications enter a bounded nonblocking local mailbox (prototype only; not a logging or hosted routing contract). A generation-owned write slot serializes frames; physical close unblocks pipe I/O. Per-call cancellation during an active write, generation restart, initialization, progress mapping, frame limits and notification allowlisting remain open. No forwarding adapter or dispatcher wiring yet. Initial tests cover duplicate original IDs, out-of-order responses and idle notifications before/after calls; passed five rounds.

M1 adapter separates Write from Read using begin/await/retire. One logical connection accepts one call; closing it retires its mapping without closing the physical connection. Capacity and late-response isolation, shutdown and physical child tests added; race results pending. The physical fixture is sequential, so out-of-order completion is verified separately with SDK in-memory transport. Notification-only writes, initialization, generation replacement and active-write cancellation are not supported yet.

## M1 acceptance and M2 start

M1 isolated core accepted: race run 161131d6-935b-4345-a5cc-f21403125c90 passed eight tests in three rounds. Parallel physical child returned fast response within its 200 ms read window while slow handler slept 350 ms; pressure fixture exercised 192 calls, bounded admission and duplicate IDs. Queued write cancellation on logical Close passed. This supersedes the earlier sequential child fixture for M1. M2 adds logical deadline retirement and completed-response preservation interfaces; monotonically allocated IDs prevent late response reassignment within a generation. New retirement regression and race run pending. Active physical writes still belong to generation context; cancellation mapping, partial-write policy, initialization and generation replacement remain open. No production integration.

## M2 recovery checkpoint

Recovered the existing working tree at f1c38f4. Fresh race run passed 13 tests in each of three rounds (39 passes), including cancellation ownership, deterministic active-write cancellation, SDK IOTransport with blocked io.Pipe, and isolated generation replacement. Persistent local evidence: /tmp/tunnel-m2-recovery.log and .status. Active-write cancellation retires the physical generation conservatively; queued cancellation remains per-call. Generation manager rejects stale generation numbers and closes the previous router without replay. Production restart callback, initialization barrier, cancellation dispatcher wiring, and hosted session identity validation remain outstanding.

## M2 initialization and dispatcher interface checkpoint

Opt-in per-generation initialization state rejects operational calls before successful initialize and initialized notification write; ping and server/discover are exempt. Duplicate initialize is rejected; retirement of pending initialize fails the generation. Generation manager fences child-loss events by generation number and exposes the existing dispatcher cancellation-connect interface; logical adapter accepts initialized and cancelled notifications. No changes to serialized transport or production factory. Targeted multiplexed and serialized race regression passed three rounds (/tmp/tunnel-m2-barrier.log, .status). Remaining: production stdio child-loss/reconnect factory integration, initialized shim compatibility and repeated hosted initialization semantics, dispatcher end-to-end cancellation test, malformed/numeric cancellation and cancellation/write ordering review. Current initialization test covers basic state transition and generation reset only.

## M2 factory and compatibility checkpoint

Experimental exclusive STDIO factory attaches child-loss callback, fences the preceding generation (the child increments its generation before callback), checks generation after router installation, and does not reconnect for cancellation. Optional initialized shim runs before returning initialize response; identical raw initialize parameters can reuse the successful result after readiness, while different parameters fail closed. Self-contained modern requests bypass the legacy barrier. Cancellation validates notification shape and typed ID and rejects targets not yet written. Added physical child kill/reconnect and shim/repeated-initialize tests; not yet executed. Full repository test is still linking; avoid concurrent builds under memory pressure. Production factory selection, actual dispatcher cancellation end-to-end and compatibility review remain outstanding.

### M2 integration checkpoint

The combined race run passed mcpclient and dispatcher packages. A real Processor-to-multiplexer in-memory integration test now verifies cancellation bypass, downstream ID translation and both response posts (three race-enabled runs passed). The experimental constructor is for integration testing only, not runtime selection. Router termination now requests generation-specific child recovery. Initialize result reuse is restricted to the same nonempty trusted session and identical raw parameters; distinct sessions are rejected pending a negotiated compatibility policy. Delayed cancellation across generations with reused upstream IDs remains unresolved: session ID alone cannot identify the original generation. Do not enable multiplexed mode in production until this contract is resolved.

### Generation recovery acceptance and remaining contract

Physical factory restart test now exercises both child kill and router cancellation while the child is initially alive, verifies replacement generation and ping, old logical handle failure, and cancellation fencing. The manager and router reject cancellation after any generation replacement for the manager lifetime, including direct notification writes. This conservative fence prevents stale cancellation from affecting reused IDs but also disables valid cancellation after recovery. It is not a production solution; a trusted upstream generation/request incarnation contract is needed. Legacy cross-session initialize remains fail-closed; modern self-contained requests retain the existing bypass. No cross-session cached initialize response is shared. Combined race regression passed all three packages. Production selection remains disabled.

### Control-plane contract audit

Reviewed wiretypes.BaseRawPolledCommand, RawJSONRPCPolledCommand, controlplane.PolledCommand, internal command types, queue listener and tunnelctx. The opaque request_id identifies each command, not the cancellation target; shard_token is response routing only; created_at and trace metadata do not establish target incarnation. SessionID is optional. Poll response-routing generation is not the local STDIO generation. No documented target incarnation exists in the inspected client contract. Server implementation was not available in the local checkout. A bounded lifetime registry of previously forwarded (trusted session, typed RPC ID) pairs could allow cancellation for never-reused IDs after recovery, while rejecting ambiguous reuse; overflow must fail closed. This is a proposed local-only refinement, not implemented. Legacy initialization sharing requires explicit server compatibility policy; modern self-contained requests do not require legacy initialization.

### Bounded request identity history

The blanket generation cancellation fence is replaced by manager-lifetime history keyed by trusted session and typed JSON-RPC ID. Default capacity is 65536 entries; no eviction. Reused identities and untracked identities (including capacity overflow) cannot be cancelled. Fresh tracked identities remain cancellable after child replacement. Reservations are conservative even if a write fails. History does not survive Tunnel Client process restart; the upstream identity contract is still required for that boundary. Capacity bounds entry count, not total identifier bytes. Dedicated race tests passed three runs, covering numeric/string IDs, cross-session identity, overflow, reused IDs across generations and fresh cancellation after replacement. Legacy multi-session initialization remains unresolved.

### History memory and process boundary review

History keys now use fixed 32-byte SHA-256 digests of length-delimited session identity and SDK-encoded typed RPC identity. At 65536 entries the key payload is 2 MiB, excluding Go map overhead and transient encoding allocations. Digest collision conservatively merges identities. History is process-local; a Tunnel Client restart loses prior reservations. Without a trusted upstream incarnation or durable history, delayed cancellations across process restart cannot be distinguished. Production enablement must explicitly address this boundary. Added Processor integration test for reused identity cancellation rejection; joint race regression passed (mcpclient, dispatcher, dispatcher/internal).

### M3 notification routing checkpoint

M2 conditionally accepted. M5 must review process-restart cancellation identity and legacy multi-session negotiation before production enablement. M3 prototype remaps progress tokens to downstream request IDs, restores original tokens and timeout ack IDs, and adds request-scoped timeout warning writes. Per-call notification queue capacity 8; local allowlisted namespace mailbox capacity equals router limit; payload limit 16 KiB; overflow/unknown messages counted and dropped. Local mailbox is not hosted dispatch. Remaining: local redacted logging consumer, strict allowlist, terminal response ordering, timeout ack validation, lifecycle and overload acceptance.

M3 second checkpoint: previous joint and ordering regressions passed. Local consumer attached to experimental stdio factory; exact allowlist test/execution, payload discarded before enqueue, method-only logging, aggregate drop counts every five seconds. Added ordering, unsolicited/duplicate ACK, invalid warning recovery, 1000-progress overload and local redaction tests. Joint race regression passed. Local execution status fields are intentionally not logged yet; M6 schema must define safe fields. ACK reservation now follows write-slot acquisition and pending identity revalidation. Router close joins its single local consumer; generation replacement and close tests added. Consumer lifecycle (10 runs), cancellation gate and Processor cancellation (20 runs each), and final joint race regression passed. M3 isolated acceptance complete. M4 runtime integration and M5 production gates remain.


## M4 local integration checkpoint

Select multiplexed STDIO explicitly using YAML `mcp.stdio_forwarding_mode: multiplexed`, environment `MCP_STDIO_FORWARDING_MODE=multiplexed`, or CLI `--mcp.stdio-forwarding-mode=multiplexed`. Precedence: CLI, environment, YAML, default serialized. No automatic fallback. HTTP/SSE/Harpoon transport selection unchanged.

For compatible downstream Toolkit diagnostics, the selected STDIO wrapper supplies `terminal-toolkit/stdioForwardingMode` in `tools/call` `_meta` (`serialized` or `multiplexed`), preserving the existing response deadline and unrelated metadata. Non-STDIO routes remove this reserved key from well-formed metadata; malformed or ambiguous metadata is preserved rather than rewritten. Toolkit reports it per request in `systemInfo.mcp` with `modeSource: request-metadata`, or `unknown` / `unavailable` when absent. It is observational, not an authenticated transport assertion or authorization input. Direct callers may supply their own hint. The opt-in cross-project test `go test -tags terminal_toolkit_integration ./e2e -run '^TestHarnessStdioToBuiltTerminalToolkitSystemInfo$' -count=1` requires explicit absolute `TERMINAL_TOOLKIT_NODE` and `TERMINAL_TOOLKIT_ENTRY` and uses the local built Toolkit under isolated headless configuration; it is not deployment acceptance.

The raw STDIO child is owned by the multiplexed factory; its reader starts at child startup and restarts with the physical generation. Existing ProtocolObservation receives generation-bound request tokens, matched responses, catalog invalidation and failure evidence. Tokens are reserved before physical write to avoid fast-response races; reader termination records pending observation failures before clearing the map.

Local acceptance: lifecycle race tests (three rounds), observation and queued warning regression (20 rounds, 60 checks), and joint runtimeconfig/mcpclient/dispatcher race tests passed. This is not full repository or hosted acceptance. No production service was restarted.

Remaining M5 gates: real Fx and hosted multi-session negotiation, cancellation identity across process restart, hosted/cross-platform general child lifecycle logger acceptance, M5.4 residual resource/preservation gates; local full repository regression subsequently passed (see M5.4). Local notifications remain method-only; M6 payload schema is not finalized.

### M5.1 scoped local acceptance

Raw STDIO ownership is exclusive for the factory lifetime; reject duplicate owners, existing legacy callbacks and started children. Child-loss callbacks carry the exact generation; stale callbacks cannot retire the replacement. Router configuration precedes reader startup. Local notification consumer shutdown cancels its wait for a blocked sink; one shared slot across generations bounds abandoned logger workers to one per manager. A permanently blocked sink may retain that worker and subsequent local logs may be skipped; this is not a guarantee for synchronous child lifecycle logging (including restart warnings), which is addressed separately below. Retain received/dequeued/logged counters under router mutex for diagnostics; no payloads, no unbounded history. Counters describe stages, not guaranteed delivery.

Two earlier combined runs failed at first idle timeout under resource contention; ten isolated rounds, five diagnostic rounds and thirty repeated binary rounds passed without increasing timeouts. Root cause not reproduced or proven. Full mcpclient race binary and runtimeconfig/dispatcher joint race passed (e41586a5-c62f-421d-b941-f24d60d75a96, exit 0; runtimeconfig cached). M5.1 local scope accepted, not production readiness. Remaining gates above stay open.

### M5.1 general lifecycle logging isolation — Linux ARM64 locally accepted

All stdio lifecycle Info/Warn calls, including eager reader installation failure, enqueue into a transport-lifetime FIFO of 32 entries. One lazy worker invokes the sink outside lifecycle locks. Full queues drop new entries and increment a counter. Stop closes admission and discards queued diagnostics without joining a blocked handler; a permanently blocked handler can retain one worker per transport. Late callbacks cannot start a replacement worker. Logging is best effort, uses a detached background context, and may be lost on shutdown. This applies to serialized and multiplexed child lifecycle paths without changing forwarding mode selection. The separate local notification logger retains its existing bound. Child stderr and arbitrary external callbacks are not covered. Linux ARM64 specialist race x3 passed twice (7.616s and 8.360s); uncached full mcpclient race passed (24.106s), execution 1ee3fd8a-3248-4002-ac1a-b77887d9539e exit 0. Joint uncached runtimeconfig/dispatcher/internal race passed (c0b6a554-6b73-4877-a8c2-ff4a6c57c266, exit 0). Direct eager reader installation failure fixture closes the factory without canceling its context before child start; the actual callback queues the warning while the sink remains blocked. Race x3 passed (1.086s). Local acceptance only; hosted and cross-platform gates remain open. An already dequeued record may reach the sink during shutdown; no flush guarantee.

### M5.2 cancellation identity

Control-plane command headers supply the MCP session ID, but neither that ID nor the cancellation requestId establishes a target incarnation across Tunnel Client process restart. In-memory history is bounded and survives child generations only. The runtime multiplexed factory therefore rejects all external cancellation connections and its routers reject cancellation on ordinary connections as defense in depth. No fallback to serialized or raw writes. Local deadline retirement and serialized mode are unchanged. The isolated experimental adapter retains the previous history-based behavior for tests only. A future trusted upstream target-incarnation contract is required to restore external cancellation; do not infer it from arbitrary params, timestamps, or a fresh local epoch. Dispatcher currently maps connection rejection to terminal notification ACK HTTP 502, not success; hosted interpretation remains unverified. Fresh-manager restart simulation and six specialist race tests x five passed; Dispatcher ACK regression and joint race passed (9070ef34-f9d8-4a8c-9588-240bd3837ebf).

### M5.4 scoped local resource acceptance

Logical admission is nonblocking with manager-lifetime capacity max(1, pending limit)+1. Close releases one slot, clears pending references, and unregisters owner cancellation callback. Owner cancellation closes the handle; a completed unread response retains its slot across generation loss until Close or owner cancellation. Dispatcher defers owner cancellation until command forwarding exits. One concurrent reader is allowed; terminal consumption clears the pending reference. The multiplexed-only STDIO reader caps newline-delimited input at 16 MiB before SDK decoding; oversized frames terminate the reader. Raw result size is checked before full JSON-RPC encoding, which also accounts for error data. Oversized decoded responses become local errors. Serialized mode is unchanged.

Multiplexed race x3, full mcpclient race, runtimeconfig and dispatcher joint race passed (c2526522-585c-4147-bdad-d058fb61deb1, exit 0). Logger redaction test now synchronizes on actual log completion; raw oversize short-circuits encoding. No test deadline increase.

Dedicated local fixtures cover owner cancellation of a buffered response, retired initialize, retirement during the initialized shim, structured Error Data and actual oversized child stdout. Completed initialize responses remain deliverable when the generation is already retired or retirement is observed during shim failure with a live read context. No replay to a replacement generation. Live shim failures still return errors; retirement observation ordering is not an unconditional delivery guarantee.

Full repository race initially passed all tested packages except localproxy (c295d220-2f12-4bba-b1af-63ee6b75a5ab). Seven startup tests inherited LOG_LEVEL=debug without LOG_FORMAT; the rejection rule is unchanged from f1c38f4. TestMain now clears both variables before parallel tests. With the original ambient debug setting, uncached localproxy and full repository race passed (09ad6957-120e-4cca-845e-ed3910646799, exit 0; remaining packages reused successful cache entries). Earlier multiplexed race x3 had one Response Limit deadline failure at 5.51s; unchanged isolated x3 passed at 3.92/4.62/3.32s (b4f70d74-68c2-4e4e-ba9d-ed9abfb0ddb2). Load sensitivity suspected, not proven; no deadline increase.

Residual production gates: cancelable owners that never cancel still require explicit Close; in-flight operations and temporary encoding allocations are not a total heap bound. Live shim failure and retirement observation ordering remain compatibility boundaries. Hosted preservation/oversize, real Fx opt-in lifecycle and multi-conversation acceptance remain pending, as do M5.1 hosted/cross-platform lifecycle logging acceptance, M5.2 trusted cancellation identity and M5.3 deferred legacy negotiation. This is scoped local acceptance, not production readiness. Serialized remains default.

### M5.4a physical installation separation — locally accepted

Factory ensureRouter and ensureRouterLocked install or validate the physical reader without acquiring a logical slot. Child startup and Fx OnStart use ensureRouter; logical Connect retains the factory mutex across installation and manager admission. Generation fencing and shared slot capacity are unchanged. Real child restart under saturated admission, repeated and concurrent installation/Connect, and preservation fixtures passed three specialist race rounds (79272819-7874-47d2-9c39-cf6b6ec2e021). Full uncached mcpclient race passed (81702889-1fae-42ef-8cf9-d5f7e3b4be89). Real Fx and hosted acceptance remain open.

### M5.4b owner context contract — locally accepted

Runtime and experimental multiplexed logical Connect reject noncancelable owners before admission or installation, preserving existing context errors. Background, TODO and WithoutCancel are rejected with ErrNoncancelableOwnerContext. Dispatcher creates a cancelable command context and defers cancellation; eager installation is independent. Shared ForwardingTransport and serialized behavior are unchanged. External multiplexed callers must cancel or Close; a cancelable owner that never cancels remains caller responsibility. No TTL or forced generation cleanup.

Owner contract fixtures cover rejection without slots or installation, expired/canceled contexts, and 32 cancel/Close races per round. Specialist race x3 passed (4828954e-7439-4170-a675-d9093dc7b82c). Uncached race across mcpclient, dispatcher, dispatcher/internal and runtimeconfig passed (5458832b-50e3-4cb1-8a01-b4a3061e658b, exit 0; package times 23.414s, 1.238s, 1.549s, 7.193s). Wall time 38m45s included abnormal toolchain/system delay; recovered without intervention, root cause unconfirmed. External callers cannot be audited locally. Scoped local acceptance only.

### M5.4c combined lifecycle fault injection — locally accepted

Existing coverage includes owner cancel/Close races, isolated active/queued write cancellation, real pipe cancellation, generation replacement, single saturated real-child restart, stale generation fencing, buffered response and retired initialize preservation, and pre-installation invalid owner rejection. Combined cases extend these fixtures:

| Scenario | Required assertions |
| --- | --- |
| Owner cancel versus replacement and Close | Exactly-once slot release, no stale pending entries, fresh generation remains usable |
| Owner cancel during blocked Read or active/queued Write | Bounded completion, no leaked pending or slots; preserve existing physical-write retirement policy |
| Repeated saturated child restart with completed responses held | Eager installation remains independent; shared capacity stays bounded; retained responses and stale-generation fencing hold |
| Factory Close versus ensureRouter/Connect | No post-close installation or orphan reader/consumer; admitted handles reclaimed by their owners |
| Invalid owner against live child | No generation, reader, pending or slot side effects |

Use deterministic barriers and bounded contexts, in-memory fixtures first and real child where necessary. Assert resource counts after explicit synchronization, not arbitrary sleeps. Run specialist race x3, then M5.4d uncached cross-package/full repository regression and document residual gates. No M5.3 resumption, no production opt-in claim.

C1–C5 specialist race x3 passed (27b727f1-a113-4b32-a7b7-dbc5c77d111c, exit 0, package 5.560s). C1 exercises 16 replacement/cancel/Close races per round; C2 separates owner and operation contexts for blocked read, queued write and active write; C3 retains an initialize response across three real child restarts at full logical admission; C4 races shutdown against installation/admission and gates initial installation inside the factory lock before physical Connect; C5 rejects invalid owners against a live child without changing router, generation, pending or slots. Reader/consumer exit checked in runtime lifecycle fixture. Coverage is scenario-based, not exhaustive scheduling or line coverage; physical Connect internal blocking stages are not individually injected. No production mechanism changes in C1–C5. M5.4d scoped local acceptance complete via split uncached regression.

## Final local split regression

Uncached repository race ed77e1f9-3521-4341-94fc-6cd24223fb28 exited 1: E2E build timeout, five mcpclient and three oauth failures; all other packages passed. After all residual build/link processes naturally exited, sequential uncached retest d2f8edba-b316-47a1-b1a7-32a9fb72742c exited 0: five mcpclient tests (4.262s), three oauth tests (1.194s), complete E2E (174.067s). No code or timeout changes between runs. Scoped macOS acceptance uses combined evidence, not a single clean repository run; underlying toolchain delay remains unproven. E2E timeout can orphan build children; bounded build lifecycle and reaping remain follow-up.

## Linux ARM64 split regression acceptance

Linux ARM64 (Go 1.27.5): CS6 codexappserver/adminui uncached race passed (2.117s/1.196s), Multiplexed race x3 passed (51.562s), and all non-E2E repository packages passed in e2a30ecb-59b4-44fe-bb40-7e23aa60a5e7. Initial E2E failed (119.362s, exit 1) on concurrent bytes.Buffer read/write in the stdio deadline fixture after asynchronous lifecycle logging; two other tests reported race detection without independently established causes. Reused exported testsupport/e2e.LockedBuffer and audited all four WithLogWriter callers; no production logger change. Sequential isolated retests passed (3.250s/1.084s/2.890s), followed by full uncached E2E race (49.385s), 8a0feed0-e823-44a8-a04f-a2795ad86b82 exit 0. Split local acceptance, not a single clean post-fix repository run. No timeout or skip changes. Hosted and Windows gates remain open.

## M5.5–M5.8 remaining mainline acceptance

M5.5 real runtime: (a) Fx mode wiring, (b) startup/initialization/reader ownership, (c) modern self-contained multi-session concurrent routing, (d) child restart/generation/preservation, (e) fail-closed cancellation/ACK/overload, (f) shutdown and full race/E2E. M5.6 resource boundary review distinguishes enforced bounds from caller responsibilities and transient allocations. M5.7 local mock control-plane compatibility covers multi-conversation, preservation, oversized response and ACK; cannot establish hosted semantics. M5.8 readiness review consolidates local, upstream, platform and hosted gates. M6 remains dependent on M5 receiver acceptance. No M5.3 resumption or CP implementation.

### M5.5a real Fx mode wiring — scoped local acceptance

TestHarnessStdioRealFxModeSelection uses the existing production app.Options/Fx harness, mock control plane and physical STDIO child. Three modes (unmodified harness default, explicit serialized, explicit multiplexed) passed uncached race x3 (1.836s, exit 0). Child raw JSONL proves actual downstream tools/call ID is unchanged for serialized and mux-prefixed for multiplexed; upstream response ID restored in all modes. Exactly one child PID recorded; harness RequireStart/RequireStop succeeded. One dispatcher worker isolates wiring from concurrency. Loader precedence remains separately covered by runtimeconfig tests; no claim of end-to-end YAML/env/CLI precedence, independent reaping, concurrent routing or hosted acceptance. Next M5.5b.

### M5.5b startup and initialization — scoped local acceptance

Production app.Options E2E covers explicit handshake, shim and modern requests not opening legacy gate. The initial run exposed a generic 502 for locally rejected operational requests; the multiplexer now preserves the serialized HTTP 409 / JSON-RPC -32002 envelope with original ID and error data, without changing admission rules. A separate real fx.New lifecycle fixture verifies eager reader installation before a subsequent hook, exclusive raw ownership, successful stop and rollback on a later startup hook failure, reader/consumer completion and child wait completion. Missing executable fixture verifies failed Start closes pipes; no child was launched. Final sequential specialist race x3 passed (mcpclient 3.778s, E2E 2.513s). Full app graph startup rollback, full regression and hosted/platform gates remain distinct; M5.5c next.

### M5.5c concurrent routing — scoped local acceptance

Real Fx E2E uses two dispatcher workers and distinct MCP session headers/command IDs with identical caller JSON-RPC IDs and modern self-contained metadata. Physical child waits for both requests before emitting responses in reverse input order; verifies overlap without sleeps, distinct downstream IDs and exact restored response payloads per command. HTTP POST order is not asserted because worker scheduling is independent of physical response order. This proves request-side head-of-line isolation, not an independent held-slow-response release gate. Mock control plane concurrent delivery and request-ID matching are opt-in, retaining sequential defaults. Final race x3 mock service, router/notification isolation and M5.5a/b/c E2E passed (1.726s, 1.302s, 2.822s). Hosted multi-conversation acceptance remains open.

### M5.5d restart and preservation — scoped local acceptance

The M5.5c fast/slow gap is closed by a loopback TCP gate: beta must be posted to the mock control plane before alpha can be emitted. The Unix real Fx restart fixture now covers both successful response before exit and child exit with a pending request, original-ID 502 retirement, distinct replacement PID, continued polling, fresh legacy initialization, exact invocation log (no replay), and replacement response including exact nested JSON-RPC error data with restored ID. Nine component generation/preservation tests race x3 passed (34.861s); initial E2E passed (4.450s), final expanded E2E race x3 passed (4.741s). Stale generation callbacks and oversized frames are covered at component level, not independently injected in full Fx. Hosted and Windows acceptance and full regression remain open.

### M5.5e cancellation, ACK and overload — scoped local acceptance

Real Fx E2E rejects unverified same/other session cancellation with empty HTTP 502 notification ACK; a gated active request with a duplicate caller ID survives cancellation from another session and completes unchanged. The saturation fixture holds two physical requests while dispatcher active=2, pool limit=2, completed=0 and queue dequeued>=3; only two requests reach the child before release, then all three complete. This demonstrates worker submission backpressure and recovery, not a full-graph router admission rejection. Logical admission exhaustion/recovery and cross-generation cancellation remain component-level evidence. Specialist race x3 passed (mcpclient 1.181s, dispatcher 1.092s), final expanded E2E race x3 passed (6.128s). Trusted upstream target identity and hosted ACK interpretation remain production gates.

### M5.5f shutdown and full regression — scoped local acceptance

Actual Fx lifecycle with a physical child and pending request stops while the lifecycle log sink is blocked; reader, consumer and child wait complete, pending read fails, pending map clears and explicit logical Close releases admission. Full application graph fixture observes a physical tool invocation and active dispatcher work before stop, then zero active, one completed and accepting=false; no matched response expected. Specialist race x3 7.649s, full uncached non-E2E and E2E race regression passed (E2E 62.265s, execution 5dbba70e-1969-44e3-8426-a4713fbe49fa exit 0). Final test-only dispatcher fixture separately passed race x3 1.408s. M5.5 local Linux ARM64 acceptance is complete, not hosted or cross-platform production acceptance. M5.6 resource review remains next.

### M5.6 resource boundary review

N = max(1, configured concurrency). Bounds are counts or encoded payload sizes, not a total heap guarantee.

| Resource | Bound | Residual risk |
| --- | --- | --- |
| Logical handles | N+1 shared across generations | Owner must cancel or explicitly Close; retained references |
| Pending requests | N per router | Request and temporary encoding bytes not globally bounded |
| Response mailbox | One response per call; 16 MiB encoded after restoring ID | Temporary decode/encode allocations; original ID retained even for rejection |
| Request notifications | Eight per pending call; 16 KiB params before and after restoration | Temporary rewrite allocation |
| Idle notifications | N method-only records | Dropped on saturation |
| Physical write | One slot per router | Underlying I/O cancellation contract |
| Cancellation history | 65536 hashed keys per manager | Overflow fails closed |
| Local notification logger | One shared slot per manager | Permanently blocked sink retains one worker |
| Lifecycle logger | 32 queued records, one worker per transport | No guaranteed flush; blocked sink retains worker |
| Generation retirement | Reader and consumer joined; no replay | Owner-held completed responses and old references |
| Build lifecycle | Test deadline minus 5s; 1s WaitDelay; single Wait | Windows post-start job assignment race; Unix escaped groups and orphan reaping |

Restored-size regression uses the production predicate with a small boundary, after the original large fixture exceeded its existing deadline. Linux normal build and group cancellation tests passed; Windows AMD64 and macOS ARM64 cross-compilation passed, including the final macOS fixture revision. Final sequential Linux ARM64 cancellation race x3, full non-E2E race and full E2E race passed (c61df7e0-6d87-47c9-9a5b-02808f38ab64). M5.6 scoped local acceptance complete. M5.7 local control-plane compatibility is next. No total heap or hosted production guarantee is claimed.

### M5.7a local control-plane contract audit

| Contract | Local acceptance evidence / remaining gate |
| --- | --- |
| Command delivery | Sequential default; concurrent mock opt-in; explicit delivery gate |
| Request correlation | Request ID independent of JSON-RPC ID; distinct outstanding request IDs required by mock |
| Shard routing | Opaque delivered token echoed in HTTP header; strict mock opt-in checks exactly one matching value before consuming slot |
| Session identity | MCP session header is not trusted conversation or target incarnation identity |
| Response preservation | Existing local coverage; expanded control-plane cases pending |
| Notification ACK | Local 502 notify_ack for unverified cancellation; hosted interpretation remains open |
| Deadline | Existing wire timeout contract; no timeout changes |
| Hosted compatibility | Local fixtures and checked-in wire contract are not live hosted acceptance |

M5.7b initial concurrent fixture uses two sessions with identical JSON-RPC IDs, distinct request IDs and independent opaque shard tokens, deterministic beta-before-alpha response gate, and no unexpected responses. Active cross-session cancellation remains fail-closed. Strict matching is opt-in and does not alter production behavior. Negative token, duplicate request ID, unmatched/undelivered/duplicate response cases now pass. Strict fixture rejects invalid shard headers with 400 and unmatched responses with 409 without consuming response slots; duplicate delivered request IDs are rejected before marking delivery. These codes are mock policy only. Final mock/wiretypes and four Real Fx scenarios race x3 passed (1.730s/1.203s/2.638s). M5.7b scoped local acceptance complete; no trusted hosted conversation identity claim. Mock/wire race x3 passed; final E2E specialist race x3 passed (1.887s).

### M5.7c response preservation — scoped local acceptance

Strict mock restart fixtures use unique command IDs and opaque shard tokens across generations, exact initialize JSON on both children, pending failure with original RPC ID, replacement error with nested data, and no replay. Concurrent preservation fixture returns beta error (-32017, nested array including null/boolean) before releasing alpha success, with identical original RPC IDs and distinct sessions/tokens. Five Real Fx scenarios race x3 passed (3.649s). Semantic JSON equality is tested, not byte equality; hosted preservation remains open. M5.7d oversized response is next.

### M5.7d oversized response compatibility — scoped local acceptance

Real Fx strict mock fixtures distinguish logical mailbox overflow after restoring a 4096-character ID (HTTP 200 JSON-RPC error with original ID; gated other session succeeds) from physical frame overflow (generation retirement, HTTP 502 with original ID, replacement PID and fresh handshake, subsequent structured error response, no replay). Physical overflow fixture has one pending request; it does not guarantee survival of other requests on the retired generation. The 16 MiB bound is not a total heap bound: temporary decoding/encoding allocations and fallback errors retaining arbitrarily large original IDs remain limitations. Final four component and six Real Fx tests race x3 passed, execution 8eaaf975-c327-443c-bd28-232c9dae058f exit 0, 94.7s. Hosted and platform gates remain; M5.7e next.

### M5.7e notification ACK compatibility — scoped local acceptance

M5.7e scoped Linux ARM64 acceptance: strict mock initialization and cancellation ACK, concurrent progress token restoration and ordering, physical timeout warning IDs and local ACK consumption verified. Initial warning fixture (98e73ab7-684f-4109-bf92-bf47641cd021) failed because 8s command deadline is below the dispatcher 10s warning lead; corrected fixture to 12s command deadline and shortened scenario timeout to 8s, no production timer change or test timeout increase. Warning race x3 passed 7.417s. Final eight MCP client, seven dispatcher and seven Real Fx named tests race x3 passed (99881643-7b62-40ae-ae0e-deda0ef55740, exit 0, stderr empty; package times 1.339/1.323/10.624s). Generation isolation evidence combines component retirement/history tests and Real Fx restart; no direct hosted ACK or stale-generation injection at full Fx. Trusted target-incarnation and hosted ACK semantics remain production gates. Next M5.7f.

### M5.7f full regression — scoped local closure

M5.7f scoped Linux ARM64 closure: strict sequential mock rejects mismatched delivered RequestID before recording or advancing a response, even with correct shard token; negative regression race x3 passed (1.034s). First full chain ddd7f92d-1e79-452a-bbd6-35f89cca1a36 failed because the Warning ACK 8s scenario timeout leaked into the shared oversized fixture. Scoped that override to Warning ACK only, restoring other fixtures to their original settings. Final sequential chain f7f016ee-797c-4c57-a8d0-d230a20355bf exit 0, stderr empty: all Real Fx race x3 55.741s, all non-E2E packages race passed, full E2E race 70.635s, diff check passed. Serialized default and experimental opt-in retained. M5.7 local only closed; M5.8 must consolidate hosted correlation/ACK and trusted incarnation, platform runtime, resource bounds (including original-ID fallback and total heap), and full Fx stale-generation injection limitations. M5.3 deferred; CP1–CP6 independent.

## M5.8 Production Readiness Review (2026-12-20)

Decision: GO for isolated local experimental development only; NO-GO for production multiplexed opt-in, default change, external cancellation enablement or hosted M6 dispatch. Serialized remains default. This is a review, not deployment authorization.

| Gate | Evidence / status | Required next evidence | Dependency |
| --- | --- | --- | --- |
| M0 baseline | Local accepted; slow/fast blocking reproduced | Actual deployed binary and hosted timing correlation | Hosted/operator |
| M1 persistent reader | Local accepted; bounded admission and routing | Platform runtime and hosted overlap | External |
| M2 generation/cancellation | Conditional; local fencing and fail-closed | Trusted target incarnation across process restart | Upstream |
| M3 notifications | Local accepted; bounded/redacted sink | Hosted progress/ACK semantics; no local event leakage | Hosted |
| M4 integration | Local accepted; serialized default and opt-in | Release artifact/config provenance and platform smoke | Local + operator |
| M5.1 lifecycle | Linux ARM64 local accepted | Real platform/hosted blocked sink and shutdown | External |
| M5.2 cancellation | Fail-closed local accepted | Authenticated target incarnation and delayed/replayed cancellation contract | Upstream + hosted |
| M5.3 legacy negotiation | Deferred; not waived | Explicit decision and acceptance before production scope that requires it | Upstream + local |
| M5.4 preservation | Scoped local accepted; split regression | Hosted semantic response/error preservation and oversized handling | Hosted |
| M5.5 real Fx | Scoped Linux ARM64 accepted | Actual Terminal Toolkit slow execute/fast read and multi-conversation hosted profile | Hosted/operator |
| M5.6 resources | Scoped local accepted; cross-compile only on Windows/macOS | Original-ID fallback size, aggregate memory budget, owner cleanup, platform process lifecycle | Local + external |
| M5.7 control plane | Scoped local accepted; final uncached race chain f7f016ee-797c-4c57-a8d0-d230a20355bf | Live correlation, ACK, progress, deadlines, generation and oversized semantics | Hosted |

Local follow-up (no gate waiver): deterministic stale-generation injection at full Fx, multi-pending physical overflow retirement, same-generation new request after logical overflow, explicit oversized original-ID fallback policy and aggregate memory stress/budget, release/config provenance and isolated rollback rehearsal. Keep owner-held handles and blocked log worker limitations explicit. Windows job assignment race and Unix escaped process groups are test build lifecycle limitations; cross-compilation is not runtime acceptance. Do not resume M5.3 or CP1–CP6 under this review.

Hosted contract: request_id identifies command, shard_token is opaque response routing, MCP session header is not trusted conversation/target incarnation. Require documented authenticated target identity binding and replay semantics across child/client restart before external cancellation; keep fail-closed meanwhile. Strict mock HTTP 400/409 are fixture policy, not hosted promises. Require authorized isolated profile with distinct conversations sharing caller IDs, exact response/error semantics, progress ordering, empty notify_ack interpretation (including 502), warning ACK local consumption, no replay or cross-session leakage, and actual Terminal Toolkit overlap. No hosted dispatch of unsolicited events.

Rollout proposal (not authorized): capture current binary hash/version, effective config and profile, baseline health/latency/error counters; verify isolated candidate artifact and platform matrix; only after all applicable gates pass and explicit operator approval, enable multiplexed on a separate test profile with bounded concurrency. Compare poll/connect/write/response timing, errors, pending/active counts, restarts, drops and memory against baseline. Any cross-session misroute, replay, lost response, unexpected ACK, unbounded growth or shutdown failure is immediate stop/no-go; latency/error thresholds must be agreed before rollout. No automatic fallback or replay of in-flight requests. Rollback requires operator-approved drain/stop, restore known-good binary/config, explicitly set --mcp.stdio-forwarding-mode=serialized (or remove conflicting CLI override and set MCP_STDIO_FORWARDING_MODE=serialized / mcp.stdio_forwarding_mode: serialized), verify effective mode and health, then smoke test. No live restart in this review. Rollback rehearsal remains pending.

M5.8 review complete; production gates remain open. M6 local receiver coordination remains dependent on explicit scope decision; hosted dispatch prohibited. No production readiness claim.

## L1–L3 Local Production Gate Hardening

L1–L3 scoped local acceptance (Linux ARM64): `multiplexed_gate_test.go`, real Fx lifecycle with physical child and production router/factory. `TestMultiplexedRealFxMultiPendingOverflow` and `TestMultiplexedRealFxLogicalGenerationRecovery` passed race count=3, -p 1 (6 top-level runs, 48.474s, exit 0, stderr empty; execution 31b13e67-e745-43e7-954c-7ba3f323934e). L1 injects old manager and child loss callbacks while replacement has one held pending request, checks generation/router/count and both released original IDs. L2 child waits for second request before physical overflow, both reads fail, old pending clears, terminal frame-limit error and replacement generation are observed. L3 checks restored 4096-byte ID and mailbox error, then new successful request with same child generation, manager generation and router. Separate full E2E same-PID recovery passed race count=3 (27.119s, e1365622-bcbb-47ef-9c22-ee9ef61e1cec). Initial fixture omitted modern initialization metadata; corrected and checked preserved error. Combined fixture exceeded its 15s deadline during logical read; split independent scenarios without increasing per-test timeout. Callback injection is synthetic, not hosted stale-frame injection; L2 does not assert exact individual read errors or a child replay journal. No new full-suite run. L4–L7 and all external production gates remain open; Serialized default, Experimental Opt-in, M5.3 deferred, CP1–CP6 separate. Production NO-GO unchanged.

## L4 Oversized Original ID Fallback Policy

L4 scoped local acceptance (Linux ARM64): enforce the 16 MiB encoded terminal JSON-RPC response budget after restoring the original ID, including JSON escaping, and recheck the mailbox fallback. If neither response fits, deliver an internal terminal sentinel (nil mailbox response mapped to ErrMultiplexedResponseUnrepresentable), never truncate or replace the ID, never synthesize a second oversized error, and close the affected logical handle without retiring the physical generation solely for this condition. Cached initialize and initialization barrier replies are checked. The multiplexed factory advertises JSONRPCResponseLimit; dispatcher checks connect/write/read fallback, preserved error and final response payloads. Serialized does not advertise this capability. Existing physical overflow retirement remains unchanged. No-response suppression is not a hosted acknowledgement contract. Temporary encoding allocations and aggregate memory remain L5 concerns.

Evidence: c9b114d0-b107-4021-89f9-3610db040d22 exit 0, stderr empty, six MCP client and five dispatcher top-level tests race count=3 (21.586s and 1.090s), including escaped oversized ID, concurrent survivor, subsequent request, cached initialize/barrier and five dispatcher paths with/without budget and logical close assertions. 8580d9d4-a56e-4af6-ab63-97a7bc47c733 exit 0, stderr empty, Real Fx ModeSelection/Initialization/LogicalOverflowRecovery race count=3 (28.395s), all TestSerializedForwardingTransport* race count=3 (1.077s), git diff --check clean. Earlier dispatcher fixture compile failure corrected. The dispatcher budget fixture uses 256 bytes, not a hosted oversized-ID round trip; actual Serialized E2E covers ordinary mode/initialization compatibility, not an oversized-ID hosted exchange. No new full-suite run. Hosted handling of suppressed replies, external platform gates and L5–L7 remain open; production NO-GO, Serialized default, experimental opt-in, M5.3 deferred and CP1–CP6 independent.

## L5 Aggregate Memory Budget — foundation

L5.1–L5.2 foundation: a proposed 64 MiB retained-payload budget per generation manager, shared by replacement routers. This is not a heap/RSS cap. tryReserve is capacity-nonblocking (mutex-protected), rejects negative or over-budget sizes without changing usage, tracks peak, and returns an object-owned idempotently released lease. Generation retirement must not reset outstanding leases. No callback or router lock acquisition under the budget mutex.

Ownership contract for subsequent integration: reserve before retaining request ID, owner, method, progress token, request buffers, response and notification payloads or initialization cache copies; transfer leases with retained objects; release only when the final accounted owner relinquishes the object, including write failure, read/close races and old-generation handles. Pending-map deletion alone is not release. Idle queue and logger ownership require separate accounting. History retains fixed 32-byte digests (2 MiB key payload at 65536 entries), not original IDs; preserve no-eviction cancellation fencing. Map overhead, SDK decoding, dispatcher-owned objects, encoding scratch, GC and allocator overhead are not covered by the foundation. Admission must fail closed without waiting for capacity, preserve L4 bounded fallback and Serialized behavior. Actual reservation integration, category limits, encoding accounting and stress acceptance remain pending.

Foundation tests: TestMultiplexedMemoryBudgetReservation and TestMultiplexedMemoryBudgetGenerationSharing, race count=3, exit 0, 1.071s; diff check clean. Tests exercise synthetic leases, not actual payload admission. Production gates unchanged.

### L5.3 Logical Request Admission

L5.3 scoped local acceptance: logical forwarding Write reserves method bytes, owner bytes, raw string ID bytes (8 for non-string), and twice Params length before router admission. Capacity failure returns ErrMultiplexedMemoryBudgetExceeded without waiting; dispatcher closes the handle and applies the existing L4 encoded terminal response limit. Request lease is held while writing, reading or pending; Close and terminal Read release after active operations finish. Shared budget survives generation replacement. Tests cover saturation, old completed response retention across replacement, owner cancellation, blocked write close, read/close byte accounting, and dispatcher small/oversized admission fallback. Execution 73ce44e5-93ef-419f-8956-f6aadbcf9f88 exit 0 (21.712s client, 1.091s dispatcher); a5feed89-34f1-4dc3-95ed-ed4d624d9866 exit 0 (22.430s client, 1.091s dispatcher), race count=3, stderr empty, diff check clean. This is request accounting only: direct internal router.begin callers bypass forwarding admission; cached initialization copies, returned responses, notification queues, history and transient encoding are not independently charged yet. The two-Params estimate is not an allocation bound. No new full-suite or hosted run; Serialized path unchanged, production NO-GO and L5.4–L5.7 remain open.

### L5.4a Response Mailbox Accounting

L5.4a scoped local acceptance: reserve encoded restored response bytes before enqueue, including cached initialize replies and bounded fallback; nil terminal when neither fits. The mailbox lease survives generation replacement and notification-first requeue; direct await discards on return/cancellation, logical Read/Close coordinate active reader ownership, and write failure discards any buffered response. Initialization success is cached only when a successful response is admitted; if child success cannot be delivered, cancel the generation. Ordinary admitted child initialization errors retain existing semantics. Race x3 final execution 97cec4f3-30d8-46c7-86d5-e3f647bd41bf exit 0, stderr empty; earlier fixture failures corrected by waiting for response routing and concurrent initialize write/peer read without increasing timeout. Coverage includes synthetic saturation/fallback/zero capacity, cancelled await, buffered close/read race, old-generation response retention and initialization exhaustion. No new full-suite or hosted acceptance. Encoded size is an accounting proxy, not heap usage; original ID may be conservatively charged in both request and response; returned dispatcher-owned data and transient encoding are excluded. Initialization cache copies, notification/idle queues, history and direct router request admission remain open. Ordinary initialization error compatibility reviewed in code, not separately fault-injected. Production NO-GO unchanged.


### L5.4b Notification and Idle Queue Accounting (2026-12-20)

Scoped local acceptance: reserve restored method + params bytes before queue admission; idle entries retain and charge only the allowlisted method. Queue capacity or shared budget exhaustion drops the notification without retaining a lease. Timeout ACK consumes warning eligibility before admission, preserving the existing drop policy. The router mutex protects the pointer-keyed lease map; dequeue releases the queue reservation, mailbox discard drains remaining notifications, and physical reader retirement drains idle entries. Old logical handles retain their queued notifications across generation replacement until read or close. Owner cancellation closes the handle; active readers defer mailbox cleanup. Response mailbox reservations remain independent.

Specialist race x3 passed (execution 0c18220e-53ee-4808-b720-d4d897689c2f and final 9dd65f4d-0e0a-4f30-99a1-1ef670346c57, both exit 0, stderr empty). Fixtures cover restored token bytes, ACK budget drop and duplicate rejection, queue overflow, generation replacement, concurrent read/close, cancellation and local consumer dequeue/redaction. The read/close fixture permits either outcome and does not force an active-reader interleaving. Initial execution 3c923a46-14da-4bca-a5b0-67c80a223a60 is unavailable and not counted as evidence. Accounting covers retained queue payload, not downstream caller ownership, logger closure overhead, SDK scratch or heap/RSS. No full suite or hosted acceptance in this step. L5.4c cache accounting and subsequent L5 gates remain open; Serialized default, experimental opt-in, M5.3 deferred and production NO-GO unchanged.

### L5.4c Initialize Cache Accounting (2026-12-20)

Identity (owner + raw Params) is reserved before copying or entering state 1. Successful child Result bytes are separately reserved before mailbox admission; the restored response mailbox owns its encoded-size reservation and an independent Result copy. Cache publication occurs under the router mutex only after successful mailbox admission. State transitions: 0 -> 1 on admission; 1 -> 2 on admitted success; 2 -> 4 on initialized write reservation; 4 -> 3 only after successful write and live generation check. Genuine admitted child errors return to 0 and release both cache leases; undeliverable child success, physical write failure or abandoned original initialization retire the generation. Reader retirement clears identity/result/state; old logical mailbox reservations survive independently until consumption or discard. Cached repeats require matching nonempty owner and raw Params in state 3; they do not trigger a new shim or retire a healthy generation on abandonment.

Specialist race x3 passed on Linux ARM64 (1.232s, exit 0): identity/write failure, pending/buffered cancellation, separate result/mailbox exhaustion, genuine child error retry, cached abandonment, cross-generation reservation and mutation isolation. Initial fixture failures were synchronous in-memory write/read ordering, corrected without increasing timeouts. The previous broad execution 66e72313-8424-4df5-92c4-a328dab42082 is unavailable and not counted. Scoped local acceptance complete: broad Multiplexed race x3 passed (execution 95a3fab0-0811-4303-a1ed-100fd9975bf5, exit 0, package 108.416s, stderr empty). Durable evidence at /tmp/tunnel-l54c-race.ZsswON42 confirms command, baseline HEAD, stdout, stderr, exit-code and all 17 multiplexed source SHA-256 checks. No full repository or hosted acceptance. Scope is retained payload accounting, not heap/RSS or transient encoding. Direct router request admission, history, integrated stress and hosted acceptance remain open. Serialized default, experimental opt-in, M5.3 deferred and production NO-GO unchanged.

### L5.4d History Accounting (2026-12-20)

Scoped local acceptance: charge 33 retained payload bytes per unique history entry (32-byte digest plus ambiguity flag), at most 65,536 entries, against the shared 64 MiB budget. Duplicate identities become ambiguous without another charge. First failed new-key admission permanently seals new-key admission for this history lifetime; known keys still become ambiguous on reuse. Unknown keys never acquire cancellation eligibility after capacity recovers. Cached initialize identities also enter history. Manager owns shared history across child loss and replacement; standalone router owns its history until reader retirement. Shutdown closes history under its mutex and releases all leases idempotently. No eviction or request rejection solely due to history exhaustion.

Specialist race x3 passed (1.113s); initial fixture failures corrected to include history occupancy in saturation calculations, without timeout increases. Final broad Multiplexed race x3 passed (execution 77493515-f733-4ff6-a40e-8ecd2eb18df6, exit 0, package 109.450s, stderr empty); durable evidence /tmp/tunnel-l54d-race.1eWbiRhy, all 17 source SHA-256 checks matched. Fixtures cover budget seal/recovery, duplicate accounting, cross-generation ownership, child loss, shutdown and concurrent reserve/close. Payload accounting excludes map/lease allocation and transient hashing. Permanent seal deliberately sacrifices cancellation eligibility for new identities, not ordinary request availability. No full repository or hosted acceptance. L5.4e direct router request admission and later gates remain open; Serialized default, experimental opt-in, M5.3 deferred and production NO-GO unchanged.

### L5.4e Direct Router Admission (2026-12-20)

Scoped local acceptance: direct begin reserves the same request payload formula as forwarding before routing admission; forwarding retains its existing handle-owned lease and calls beginReserved without a second lease. Direct physical requests retain their lease until both write return and routing terminal state, including early response, explicit retirement, write failure and generation replacement. Cached initialize releases its temporary request lease after mailbox admission; cache/history/mailbox accounting remains independent. Direct call retires after await. Budget exhaustion precedes pending insertion and child write.

Initial cache fixture occupancy assertions and missing test import were corrected without timeout increases. DirectAdmission specialist race x3 passed (1.084s, /tmp/tunnel-l54e-special.vsH2kqai); final broad Multiplexed race x3 passed (execution 1e2cc7cb-a5d8-44b0-8de6-785d58b71a34, exit 0, 109.283s, stderr empty, /tmp/tunnel-l54e-race.GJ4rCQNA, 17 source SHA-256 checks matched). Deterministic write gate covers early response, retirement, replacement and forwarding exact accounting. No full repository or hosted acceptance. Serialized default, experimental opt-in, production NO-GO unchanged.

L5.4f proposed integrated acceptance: combine request, response mailbox, notification, initialization cache and history occupancy in one shared budget; verify exact accounting at saturation and recovery, old-generation retained leases alongside new admission, shutdown reclamation after owners and active writes finish, and concurrent failure/cancellation paths. Preserve independent reservation lifetimes, history seal and L4 no-response policy. Use deterministic barriers, specialist and broad race x3 with durable evidence; do not treat separate specialist passes as integrated acceptance.

### L5.4f integrated acceptance design

Ownership matrix: forwarding request -> logical handle until write/read/close finish; direct request -> pending until write return and routing terminal; response -> mailbox until consumption/discard; notification -> queue until dequeue/drain; initialization identity/result -> router until cache clear; history -> manager until shutdown (standalone router owns its own history). Replacement must preserve old mailbox/active write leases, not reset the shared budget. The integrated fixture uses 512 bytes, actual initialize/cache, direct and forwarding requests, allowlisted notification, history, exact saturation, concurrent retirement and response, replacement and final zero. Synthetic filler only supplies remaining capacity. Additional failure/shutdown interleavings remain subject to final review. Specialist race x3 passed (1.078s, /tmp/tunnel-l54f-special.oMVkuRaT); broad acceptance pending.

### L5.4f integrated scoped local acceptance (2026-12-20)

Final integrated specialist race x3 passed (1.077s, /tmp/tunnel-l54f-special.8WH199bZ). Final broad Multiplexed race x3 passed (execution f768764e-86f2-4c28-9090-df850a4a50c2, exit 0, 109.070s, stderr empty, /tmp/tunnel-l54f-race.IEnde7R0, all 18 source SHA-256 checks matched). Mixed 512-byte and shutdown 128-byte fixtures verify exact shared occupancy, saturation/drop/recovery, cache and history ownership, concurrent retirement/response, history seal, active write across replacement, concurrent cancellation/shutdown, independent forwarding close and final zero. Ownership matrix remains as recorded above. Independent I/O write failure is covered by existing direct and initialize specialist fixtures; the mixed shutdown fixture exercises cancellation-induced write failure, not arbitrary independent I/O fault interleavings. No claim of exhaustive interleaving coverage. Carry independent mixed I/O fault stress into L5.6. L5.4 retained-payload accounting scoped local acceptance complete; no heap/RSS bound or full repository/hosted acceptance. L5.5 transient encoding allocation, L5.6 aggregate stress, L5.7 final acceptance, L6 artifact/config provenance, L7 isolated rollback and external hosted/upstream/platform gates remain. Serialized default, experimental opt-in, production NO-GO; M5.3 deferred, CP1–CP6 independent.

### L5.5a transient allocation contract

SDK v1.7.0 EncodeMessage builds wireCombined then json.Encoder (EscapeHTML false) into bytes.Buffer; DecodeMessage retains raw fields; STDIO uses json.Decoder and batch queue, writes full encoding plus newline. Router and dispatcher encode before checking limits. Ownership: SDK reader owns decode buffers, router owns rewrite and mailbox preflight, forwarding owns request rewrite, dispatcher owns final response/fallback encoding. Cache copies remain reserved before retention. Retained 64 MiB is not heap/RSS; 16 MiB response/frame and 16 KiB notification limits remain. L5.5b uses allocation-free provable lower bounds before SDK encoding, exact post-encode checks remain authoritative; preserve ID, structured error data and SDK semantics, L4 no-response if fallback cannot fit. Unknown error implementations and SDK internal allocations remain residual; no hard transient heap bound claimed. L5.5c request/notification rewrite, d SDK/frame allocation, e cache/transient ownership, f integrated acceptance.


L5.5a/b scoped local acceptance: SDK v1.7.0 allocation audit and allocation-free response size lower bound, invalid UTF-8 replacement 3 bytes, compact raw JSON, original ID and structured error fields; unknown/wrapped errors retain SDK encoding. Dispatcher bounded fallback and terminal response preflight preserve no-POST and write-failure close; bounded ID validation precedes preflight, serialized path unchanged. Specialist race x3 /tmp/tunnel-l55b-final.Jmec77lo (1.264s client, 1.122s dispatcher), benchmark 0 B/op, 0 allocs/op, 2496286 ns/op for 1 MiB escaped ID. Broad client race x3 /tmp/tunnel-l55b-race.hpepcTES (101.384s, exit 0, empty stderr, 23 hashes matched before dispatcher-only correction). Final dispatcher race x3 /tmp/tunnel-l55b-dispatch.3zLcymAc (1.157s, exit 0), including write close, invalid/mismatched ID, bounded/unbounded fixtures. Lower bound is not a hard allocation cap; SDK buffers, unknown errors, aggregate transient allocation and remaining request/notification/frame/cache paths remain L5.5c-f/L5.6. No full repository or hosted acceptance; production NO-GO.


L5.5c scoped local acceptance: notification map rewrite lower bound includes decoded keys, compact raw values, replacement ID/token and punctuation; exact marshal check remains authoritative. Initialization shim includes fixed envelope overhead. Cancellation directly decodes ID and uses SDK MakeID; differential fixtures cover fractional/large numbers, null and invalid types. Warning reserves twice input Params before decode through physical write completion; release on success, decode failure, budget rejection and independent I/O failure verified. ACK consumes warning state even on oversized drop; exact 16 KiB +/-1 fixtures verify queue and release. Request lease covers raw ID, method, owner and two Params copies; progress token remains request-owned. This is accounted payload, not an upper bound on map/SDK allocations or escape expansion; generated warning ID overhead and concurrent transient buffers remain residual L5.5d/e and L5.6 work. Broad race x3 /tmp/tunnel-l55c-race.mrn7PYn3 (99.973s, exit 0, stderr empty, 21 hashes matched before test-only additions); specialist /tmp/tunnel-l55c-special.1r2cmdvi (3.520s); final added fixtures race x3 /tmp/tunnel-l55c-final.sZ1Pj7zI (1.081s). No full repository/hosted acceptance; production NO-GO.


L5.5d scoped local acceptance: experimental STDIO frame reader counts embedded newlines inside composite JSON using constant lexical state (depth, quoted, escaped); SDK remains syntax authority. Oversize is terminal, suffix withheld. SDK IOTransport fixtures cover multiline responses, batch ordering and exact limit +/-1, unwrapped reader comparison. Unsupported child calls with valid IDs now retire generation, preserve terminal reason, and prevent subsequent batch routing rather than accumulate unresolved SDK batch identities. SDK owns Decoder buffer, RawMessage handoff, batch queue/tracking; router Close joins router/consumer and closes physical pipe, not SDK decoder goroutine (no public join API). Frame cap is not a heap cap: read-ahead, whitespace, SDK copies, batch expansion and cross-generation reclamation remain residual risks; L5.5e/L5.6 must address transient ownership and stress. Serialized transport unchanged. Evidence: /tmp/tunnel-l55d-special.Ka0BqnjC (20.963s), /tmp/tunnel-l55d-sdk.TJsUHqlA (1.076s), /tmp/tunnel-l55d-race.BCUXYb26 (103.033s before policy), /tmp/tunnel-l55d-policy.aHXGhsKC (1.080s), /tmp/tunnel-l55d-final.5SWdRj1g (final broad race x3 exit 0, stderr empty, 22 hashes verified). No full repository or hosted acceptance; production NO-GO.


L5.5e scoped local acceptance: mailbox and notification encoding reserve a lower-bound lease before encoding, resize exclusively before publication, and transfer to retained mailbox ownership. Initialize identity comparison uses bytes.Equal; identity/cache copies retain prior reservations. Shim reserves twice encoded payload length, transfers the lease to PreservedMCPError, and dispatcher defers Release immediately after Write, including context-cancel and early-return paths. Replacement/shutdown preserve externally owned shim leases until consumer release. Error precedence: provable size overflow before admission; otherwise budget rejection before SDK validation, exact encoded size before resize; fallback uses same admission and nil sentinel on failure. Observation remains before mailbox publication; only provable oversized responses are classified before encoding, so exact-only overflow/unknown error behavior may differ from former precheck. Initialize cache admission may precede mailbox size rejection. Dedicated dispatcher cancellation-release and error-precedence fixtures remain outstanding; existing regression and replacement/exhaustion fixtures pass. SDK decoder, map decode, raw whitespace/copies, request rewrite and encoding scratch allocations are not hard heap bounds; downstream copies beyond the accounted shim pair remain residual L5.6/L5.7. Evidence: /tmp/tunnel-l55e-final-special.SJj0MSSR (mcpclient 1.610s, dispatcher 1.219s, race x3); /tmp/tunnel-l55e-final.ztMXVijS (104.558s, exit 0, stderr empty, 24 hashes verified). Scoped local only; no full repository/hosted acceptance; production NO-GO.

L5.5f / L5.5 scoped local acceptance: Experimental constructor optionally enables initialization barrier without exposing budget internals or changing runtime selection. Real dispatcher shim fixtures cover cancellation immediately after Write, bounded early return, POST failure and success; retained 30 MiB shim plus 10 MiB request/20 MiB shim and subsequent 33 MiB admission probe detect leaked leases. Mailbox precedence fixture covers provable overflow, budget-before-validation, invalid encoding and fallback exhaustion. Existing replacement/shutdown fixtures cover externally owned shim leases. Integrated race x3: /tmp/tunnel-l55f-final.rrNTYGF4, mcpclient 106.628s, dispatcher 24.266s, exit 0, stderr empty, 24 source hashes verified, HEAD 3768a3da30447a4f66972ac93b304f0ed1f909ea. Prior specialist /tmp/tunnel-l55f-dispatch.ek1AT8H6 lacks pre-run hashes; final run supersedes it. Scope is local selected regression, not full repository/hosted acceptance. SDK decoder has no public join; notification-only batch tracking, read-ahead, scratch allocations, downstream copies, exact-only observation overflow and initialize precedence remain residual. L5.6 must exercise mixed independent I/O faults and simultaneous cross-component ownership under generation churn, quantify transient allocation and reclamation, and preserve fail-closed behavior. Accounted payload is not a heap/RSS cap. Production NO-GO.

L5.6 plan: (a) deterministic harness with explicit generation barriers, exact retained budget snapshots and diagnostic process-wide TotalAlloc/Mallocs deltas; (b) simultaneous ownership saturation; (c) independent I/O faults and cancellation; (d) generation churn and SDK decoder/batch reclamation; (e) transient allocation and observation/initialize precedence; (f) integrated race x3. Allocation deltas are diagnostic, not hard thresholds or per-generation attribution. Router done is a join barrier, not SDK decoder join. No sleeps, timeout increases or global goroutine-count assertions.

L5.6a scoped specialist baseline: TestMultiplexedStressBaseline, 16 generations per run, explicit router done barrier, notification queue saturation, shared budget 1024 B, peak 140 B and final 0 B in all three race runs. Process-wide TotalAlloc deltas 113864/99368/96632 B, Mallocs 1045/967/965; diagnostic only, not transient peak or SDK join evidence. In-memory transport baseline, not physical SDK decoder reclamation. Evidence /tmp/tunnel-l56a-special.7tHCxRa0, race x3 1.071s, exit 0, stderr empty. Broader mixed ownership and physical SDK stress remain L5.6b-f. Production NO-GO.

L5.6b scoped specialist: TestMultiplexedStressSimultaneousOwnership extends the integrated budget fixture across three generations, retaining a real generation-1 shim while generation-2 initialize cache, cached mailbox, history, idle notification, direct and forwarding requests coexist. Exact 2048 B saturation rejects admission and drops notification; concurrent direct retirement and forwarding response, generation-3 replacement, old mailbox release, manager shutdown retaining only external shim, and idempotent shim release to zero verified. Synthetic filler supplies remaining capacity; not a natural workload saturation or physical SDK allocation test. Evidence /tmp/tunnel-l56b-special.iCtQC31r, race x3 1.083s, exit 0, stderr empty, 22 source hashes verified. Production NO-GO.

L5.6c scoped local acceptance: independent read/write fault gates cover active write, pending response, buffered mailbox, warning write, replacement and concurrent shutdown. writeChecked preserves an independent physical write error under router mutex before cancellation, without overwriting an existing terminal error; owner cancellation remains caller error when already observed. Lock order writeSlot then router mutex, released before cancellation; read-loop terminal publication uses router mutex. Ordered owner cancellation-first and fault-first fixtures pass; simultaneous scheduling is not a deterministic total ordering guarantee. Unsupported child request policy remains a separate terminal path. Initial failure /tmp/tunnel-l56c-special.NCUig3F0; corrected specialist /tmp/tunnel-l56c-fixed.DNHqapYZ; mixed /tmp/tunnel-l56c-mixed.MeORcjjJ; broad race x3 /tmp/tunnel-l56c-race.ZWzE9sKf (105.902s, exit 0, stderr empty, 22 hashes verified before test-only addition); final stress race x3 /tmp/tunnel-l56c-owner.M3ijTUUA (1.093s, exit 0, hashes verified). No physical SDK reclamation or full repository acceptance. Production NO-GO.

L5.6d scoped specialist: real SDK IOTransport over OS pipes, eight generations per run, partial frame blocked read and close-unblock observed, router done barrier, read-ahead two notification frames and stale generation rejection, old idle budget drained. SDK v1.7.0 tracks invalid notification IDs in batch unresolved map: two notifications in one batch reject duplicate ID; second notification-only batch rejects previously seen request; router retires. This bounds repeated invalid-ID tracking but is a compatibility limitation; SDK queue/batch map is not explicitly cleared by Close and no decoder join API exists. Physical read return is not proof of decoder goroutine exit or heap reclamation. No physical blocked-write fixture added in this stage; existing write fault fixtures are separate. Read-ahead fixture initially assumed one read, then oversized read buffer (Go 1.27.5 initial buffer 64 B); corrected to honor supplied buffer and count bytes. Failed evidence /tmp/tunnel-l56d-final.alMnP3XE and /tmp/tunnel-l56d-final.dmjGTfuI retained. Final specialist /tmp/tunnel-l56d-final.wAcod4Kd, race x3 1.087s, exit 0, stderr empty, 22 hashes verified. Test-only changes; integrated broad race remains L5.6f. Production NO-GO.

L5.6e scoped diagnostic: progress exact boundary ±1, SDK OS pipe large write close/unblock, observation exact-only overflow generic error fallback, and initialize cache-before-mailbox contention verified. Allocation fixture holds real shim, synthetic request lease, actual mailbox, idle notification routing and concurrent SDK partial-frame read; not full end-to-end simultaneous request execution. Retained peak 1835574 B, final zero, process-wide TotalAlloc and sparse HeapAlloc samples logged (not absolute peak or per-component attribution). Observation generic-error failure verified, not all exact-only successful-result encoding differences. Evidence /tmp/tunnel-l56e-observe.ewRrgUxM (13.150s, 22 hashes before test additions), /tmp/tunnel-l56e-final.XmPwsepP (1.773s, race x3, 22 hashes verified, stderr empty). Test-only changes. Full integrated race reserved L5.6f. Production NO-GO.

L5.6f scoped local acceptance: historical L5.6a-e and f specialist evidence files checked for exit 0, stdout, empty stderr and manifests; historical hashes represent earlier revisions, not current source. Integrated /tmp/tunnel-l56f-final.7wtxqGtn, execution 697c1caa-272f-4c19-813b-d36f933f7fd8, mcpclient 118.996s, dispatcher 25.066s, race x3 exit 0, 77 hashes verified before test-only strengthening. Concurrent 256 KiB requests and reverse-order responses now additionally verify POST request ID, restored JSON-RPC ID and exact result bytes, no duplicate posts; final specialist /tmp/tunnel-l56f-payload.9absD8YQ, race x3 1.992s, exit 0, stderr empty, 77 hashes verified. Identical response bodies do not independently distinguish swapped payloads. No production source changes in f. SDK join, queue/map reclamation, absolute heap peak, full repository and hosted acceptance remain outside scoped gate. Production NO-GO.

L5.6 parent scoped local closure: distinct large request and response payloads mapped by wire request content, reverse-order response delivery, restored original ID and exact POST payload checked per request; no duplicate posts. Final specialist /tmp/tunnel-l56-close.hPE8iWqK race x3 2.087s exit 0, empty stderr, 77 hashes verified. Integrated evidence /tmp/tunnel-l56f-final.7wtxqGtn remains valid for unchanged production sources; subsequent test-only strengthening verified separately. L5.7 must explicitly disposition SDK decoder join/batch queue reclamation, sampled versus absolute heap peak and full repository/local E2E regression. L6 provenance, L7 rollback and separately authorized external hosted/upstream/platform gates remain open. Production NO-GO.

### L5.7a Final Contract Audit (2026-12-20)

Baseline 3768a3da30447a4f66972ac93b304f0ed1f909ea. Static audit against L5.6 integrated evidence /tmp/tunnel-l56f-final.7wtxqGtn and final payload specialist /tmp/tunnel-l56-close.hPE8iWqK; no new test execution or production changes in this audit.

- Generation fencing: manager serializes replace/childLost/Close, rejects stale generation, joins old router before publication; shared history and budget intentionally survive replacement. Evidence GenerationReplacement, HistoryAcrossGeneration, StressSDKReadAheadFencing. SDK goroutine join is not implied.
- Cancellation: trusted owner and unambiguous history checked twice, including under write slot; external unverified identity rejected. Active physical write cancellation retires generation. Ordered cancellation/fault fixtures pass. Direct await selects result/context/done without strict priority when simultaneously ready; forwarding Read prechecks context/closed but later select still races. Explicitly document or resolve contract before final acceptance; no total ordering claim.
- Required fix A: readLoop unsupported child request branch unconditionally assigns terminal, unlike read error and writeChecked first-error guards. A decoded child request arriving after independent write failure can overwrite terminal. Add deterministic gated fixture and guard under router mutex; verify lock order and race.
- Required contract decision B: forwarding Read returns io.ErrClosedPipe on router done without buffered response, whereas direct await returns preserved terminal. Determine whether public forwarding contract intentionally normalizes physical errors; test dispatcher mapping and document or fix. Do not silently change externally visible error semantics.
- Initialize barrier: states 0/1/2/4/3, operational gating, cache owner/params match, abandonment retirement, shim preservation and cache-before-mailbox failure tested. initialized() does not itself check owner; assess whether trusted dispatcher/physical session contract permits another owner to acknowledge initialization; add explicit owner policy fixture before acceptance. Ping/discover/self-contained exceptions intentional.
- Routing: pending wire IDs, restored original IDs, bounded mailbox, progress/ACK token rewrite and allowlisted idle method-only queue; distinct large POST payload fixture passes. Observation is published before exact encoding/mailbox admission; generic error overflow fixture does not settle successful-result observation vs delivery semantics. Decide and test separately.
- Shared ownership: 64 MiB retained accounting, nonwaiting reservation, exclusive resize, idempotent release; shared history seal, cache, mailbox, warning and shim ownership covered by L5.6. No heap/RSS cap. Physical read/write unblock observed; SDK Close lacks decoder join and explicit batch map/queue clear. Notification-only batch duplicate invalid ID rejects and retires, compatibility limitation not supported batching. Accept only scoped physical boundary; explicit mitigation/acceptance required before production.
- Remaining gates: L5.7b resource diagnostics and residual SDK allocations, L5.7c full repository/local E2E, L5.7d final review, L6 provenance, L7 rollback, separately authorized hosted/upstream/platform. Serialized default and experimental opt-in remain unchanged. Production NO-GO.

L5.7a terminal preservation correction: deterministic decoded-child gate reproduces write-first overwrite three times on original source (/tmp/tunnel-l57a-red.lYxl0LBx, exit 1). Guard unsupported child assignment with terminal == nil under router mutex; both write-first and child-first orderings now preserve first published terminal. All three assignment sites audited. writeSlot -> router mutex in writeChecked and callbacks; beginReserved, cancelRequest, initialized and warning path release router/connection mutex before acquiring writeSlot; no reverse acquisition found in these paths. Cancellation may be invoked under router mutex in existing paths but does not synchronously join reader. Specialist /tmp/tunnel-l57a-green.nda9SXb4 race x3 1.090s exit 0, stderr empty, 77 hashes verified. Fixture models decoded delivery via connection gate, not SDK decoder internals. Full regression pending L5.7c.

Contract proposals (not implemented): retain forwarding closed-pipe normalization for compatibility, because dispatcher treats context cancellation as no POST and other read faults as terminal POST; blindly propagating terminal context.Canceled could suppress response. Preserve original cause internally, characterize dispatcher mapping. Cancellation: retain ordered guarantees and permit either result when genuinely concurrent; owner already canceled before read should win where documented, add characterization for direct await. Initialization: physical generation barrier currently global; cache owner matching is separate, automatic shim uses request context, explicit initialized notification lacks owner validation. Preserve generation-global behavior pending explicit decision, test cross-owner acknowledgement and duplicate idempotence. Observation: distinguish child capability observation from hosted delivery; current publication precedes mailbox admission and can report success despite delivery failure; recommend documenting child observation separately and testing valid result under budget rejection, not silently redefining health. SDK join/batch reclamation and heap limits remain production gates. No changes to these four behaviors. Production NO-GO.

L5.7a approved contract characterization: four router-level fixtures pass race x3 (/tmp/tunnel-l57a-contract.jJ7hFSms, 1.077s, exit 0, empty stderr, 77 hashes verified). Forwarding read normalizes independent read fault to closed pipe while direct await preserves cause; dispatcher mapping still requires dedicated end-to-end characterization. Direct await with canceled context and empty mailbox returns cancellation; with prebuffered response both select cases are ready and either result is legal in current implementation, even if cancellation preceded invocation. This is a distinction from a strict cancellation-at-entry contract; no behavior change made. Generation-global initialization accepts owner B acknowledgement after owner A initialize, duplicate initialized is idempotent and next operational wire message is tools/list. Observation valid child initialize result remains OK despite full budget and unrepresentable delivery; fixture uses direct router without requireInit, not hosted POST or cache admission. Existing cache-owner and dispatcher budget fixtures remain separate. No production changes in this characterization. Pending explicit disposition of direct await entry precedence, dispatcher mapping and SDK production limitations. Production NO-GO.

L5.7a approved cancellation entry fix and contract extension: direct await checks ctx.Err after registering mailbox cleanup, before select; subsequent concurrent events retain existing select semantics. Cross-owner initialized fixture now rejects B cache replay and accepts A identical params replay, then verifies next physical message is operational. Required initialization observation fixture exhausts shared budget with synthetic filler before valid child result, rejects cache and mailbox, preserves child observation, retires generation and returns accounting to zero. Dispatcher actual experimental transport peer-close fixture verifies one terminal POST with restored ID and error; independent injected read fault normalization separately verified at router level, not injected through dispatcher. No real hosted network POST; recording responder boundary only. Specialist /tmp/tunnel-l57a-contract-final.xlu8l7Rs race x3, mcpclient 1.190s, dispatcher 1.122s, exit 0, empty stderr, 77 hashes verified. SDK v1.7.0 decoder close has no join API; physical pipe evidence is scoped, queue/map reclamation and absolute heap peak unproven. Retain as explicit production gates, not local guarantees. Full regression pending L5.7c; production NO-GO.

L5.7a scoped local closed after rechecking final contract manifest 77/77; SDK reclamation remains separate production gate. L5.7b resource audit started: reviewed reservation/resize/release sites in router, forwarding, notifications and history. Direct leases wait for write return and terminal, mailbox leases end at consumption/discard, cache and idle queues retire with router, history survives replacement until manager close, shim survives generation until consumer release, warning lease survives physical write. Accounting is retained payload approximation, not allocation cap: SDK decoder/read-ahead/batch storage, encoding scratch, map/object overhead, downstream copies and caller-owned payloads remain outside guarantee. Prior L5.6e sparse process-wide HeapAlloc samples and TotalAlloc deltas are diagnostics only; no RSS or absolute peak proof. Added canceled-at-entry buffered mailbox lease fixture to verify new L5.7a precheck releases accounted bytes idempotently. Resource specialist race x3 launched execution 7b283193-4db2-4ba4-bd26-cffb42d8e3b2, evidence index /tmp/tunnel-l57b-resource.latest; final result and manifest verification pending. No production source changes in this step. Production NO-GO.

L5.7b resource specialist completed: /tmp/tunnel-l57b-resource.F2JHICBy, race x3 13.829s exit 0, empty stderr, 77 source hashes verified. Canceled buffered mailbox cleanup passed. Resource audit scoped accounting accepted; absolute heap/RSS and SDK scratch remain unproven. Further resource measurement and final disposition pending; no full repository regression yet.

L5.7b isolated diagnostic closure (scoped local): /tmp/tunnel-l57b-isolated.FKnyQhIn, execution c3719613-e2c9-4af6-bd4b-b193087cb349 completed exit 0; 18 fresh test processes, all exit 0 and stderr empty, 77 source hashes and both binary hashes verified. Linux arm64 Go 1.27.5 kernel 6.8.0-1057-oracle. GNU time max RSS KiB normal/race ranges: 16-generation baseline 19968–20096/46336–47232; concurrent allocation 23552–24192/56244–58000; SDK physical pipe 19072–19456/45440–46336. Concurrent retained peak 1835574 bytes all six, final zero; normal TotalAlloc delta 4028544–4029464, race 4818928–5353128; sampled HeapAlloc peak normal 4456776–4493928, race 3572304–4995992. Baseline churn retained peak 140 bytes final zero. RSS includes runtime, race instrumentation and test process; heap samples are sparse, allocation deltas cumulative, SDK scratch not separately attributed. No absolute heap/RSS cap or SDK goroutine join claim. No new production code or test changes in isolated diagnostic. L5.7b scoped accounting and diagnostic acceptance complete; full repository/local E2E L5.7c, SDK reclamation and production resource policy remain open. Production NO-GO.

L5.7c scoped local full acceptance: execution 360853e6-49ea-4603-8f18-76f81e4d95d1, /tmp/tunnel-l57c-local.5ShvMZjs, exit 0; diff, gofmt, catalog, go build -p 1 ./..., go vet -p 1 ./..., full non-race and race each 5624 pass events including subtests, 8 test skips, 61 passing packages and 8 package skips, independent E2E 600 pass events, no failures, all three test stderr empty. Four previously clean baseline Go files were gofmt-normalized (doctor_command.go, doctor_path_diagnostics_test.go, resolve.go, resolve_test.go); no intended semantic changes. Execution def2571b-0c13-4a8e-9b4a-146b4b630bd1, /tmp/tunnel-l57c-runtime.3m7raYTd, exit 0: frozen-lockfile Admin UI 10 files/50 tests passed, both native Linux arm64 runtime builds and both release archive smoke checks passed including ZIP, checksum and SBOM contracts. Node 22.23.5 differs from pinned 22.23.3; pnpm 12.14.0. Runtime binaries isolated in evidence directory, both hashes verified; archive smoke rebuilds binaries before final hashing. Both 799-entry source manifests verified before this documentation update. No new skips or test timeout increases. Native local scope only, no hosted/platform acceptance or release provenance claim; production NO-GO.

### L5.7d scoped local review disposition

Linux ARM64 local acceptance complete; production NO-GO. Reviewed tracked router, forwarding, generation, notification, history, frame, encoding, dispatcher and runtime changes and remaining tracked E2E/contract test diffs. Earlier specialist reviews cover budget/cache/stress fixtures; untracked inventory reviewed by purpose, not a fresh line-by-line audit of every fixture. Four baseline gofmt changes byte-identical to formatted HEAD. Corrected only the misleading Shim Release test comment; reversing that exact comment change reproduces both tested source hashes. No rerun claimed after comment-only change. L5.7c evidence indexes /tmp/tunnel-l57c-local.latest and /tmp/tunnel-l57c-runtime.latest: all stages exit 0, original 799-entry manifests verified before documentation changes, 796 non-document entries verified before comment correction, both runtime hashes verified. Keep eleven untracked Go implementation/test files as candidate source; exclude root pnpm-lock.yaml from future commit pending explicit cleanup (likely Corepack/PNPM initialization artifact, exact creating command unproven); preserve adminui lockfile. No deletion performed.

Serialized remains default; experimental multiplexed opt-in only. Generation fencing, first published terminal error, cancellation observed at entry, buffered response preservation on retirement, generation-global initialization with owner/params-bound cache, child observation independent of delivery, and unrepresentable original ID no-POST contracts accepted locally. Simultaneous cancellation/response select remains nondeterministic. Retained payload budget 64 MiB is not a heap/RSS cap; SDK scratch, decoder join, batch/queue reclamation, repeated downstream defensive copies and deployment resource policy remain open. Physical pipe reclamation evidence is scoped. History exhaustion seals new cancellation identities; ordinary requests continue. Real hosted ACK/POST, upstream trusted incarnation, other platforms (including Windows Job Object), release provenance and isolated rollback remain gates. Node patch-version mismatch retained. M5.3 deferred; CP1–CP6 independent. No production restart, commit or push.

### L6 acceptance plan (not started)

- L6.1 Source provenance: canonical sorted source manifest with paths and SHA-256, Git HEAD and dirty/untracked disposition; reject missing, changed or unexpected build inputs; distinguish tested snapshot from commit identity.
- L6.2 Build provenance: record Go/Node/PNPM/SDK versions, dependency lock hashes, target OS/arch, CGO and build/link flags, build command and environment allowlist; verify against actual build metadata and reject mismatches. No secrets.
- L6.3 Effective config provenance: record redacted resolved mode and source precedence (defaults/YAML/env/CLI), concurrency and initialization settings; verify serialized default and explicit experimental opt-in, reject unexpected mode or unsafe ambiguity.
- L6.4 Artifact provenance: bind each runtime flavor to source/build/config records, binary SHA-256, archive manifest/checksum and embedded/downloadable SBOM; verify actual archive contents and distinguish rebuilds. No release publication.
- L6.5 Verification: deterministic positive and negative fixtures for modified source, missing input, dirty-state mismatch, toolchain/flags/config mismatch, swapped flavor, altered binary/archive/SBOM and secret redaction; preserve commands, exit codes and manifests; local verification does not substitute for hosted/platform acceptance or L7 rollback.

### L6.1 source inventory hardening (in progress)

Added scripts/source_provenance.py and source_provenance_test.py: deterministic JSON inventory of Git-visible regular files, full HEAD, dirty state, executable bit, tracked classification and explicit untracked exclusions. Reject unmerged index, assume-unchanged/skip-worktree and unsupported index modes, missing files and symlinks. Release mode requires clean Git status; this is not proof of a hermetic build. Double inventory detects ordinary concurrent mutations, not an atomic snapshot or adversarial TOCTOU. Ignored adminui/node_modules and external inputs are outside scope; L6.2 must bind dependencies and actual build inputs. Root pnpm-lock.yaml explicitly excluded for local inventory only, not deleted. Nine specialist tests passed, including CLI mismatch, changed HEAD, index flags, unmerged and between-pass mutation. Existing release workflow unchanged. Production NO-GO. Remaining: strengthen index/content identity and strict release verification, canonical manifest schema validation, and build-input closure integration.

### L6.1 scoped local acceptance

Strict release identity compares HEAD tree and stage-zero index path/mode/blob maps, then independently hashes raw working bytes using Git blob framing and repository object format. Reject dirty release, unsupported index flags/modes, missing files and symlinks. Raw-byte policy intentionally rejects checkout transformations (e.g. CRLF or smudge filters) even if Git status is clean. Canonical JSON verification compares exact bytes against independently reconstructed inventory, rejecting duplicate keys, type coercion, unknown fields, duplicate entries and path aliases. Twelve specialist tests passed including mocked clean status with raw/index mismatch, mode mismatch and canonical negatives. Evidence index /tmp/tunnel-l61-final.latest. Local inventory explicitly excludes root pnpm-lock.yaml; no deletion. Double-pass capture is not atomic, does not defend against adversarial path replacement or ABA, and excludes ignored inputs. Manifest is unsigned and not a trust anchor. L6.2 must bind actual build closure, dependencies and immutable input handling; L6.4 binds artifacts. Existing release workflows unchanged; no production acceptance, commit, push or restart.

### L6.2a scoped local acceptance
Go build identity helper and six specialist tests passed. Native Linux ARM64 full/runtime/runtime-cloudflared builds with explicit offline environment, actual Go 1.27.5 executable, CGO=0, trimpath/buildvcs=false/mod=readonly and linked HEAD/version/flags/flavor passed go version -m and native --version checks. Full CLI exposes only Git SHA in its version output; runtime flavors expose all linked fields. Duplicate metadata path rejected. GOENV=off reports empty effective value. Evidence /tmp/tunnel-l62a-final.latest; source snapshot predates final test-only additions and documentation, not identical to final working tree. Launcher digest is not complete toolchain closure; metadata parser verifies selected fields, not all Go metadata or actual linker invocation independently. No hermetic claim. Production NO-GO.

L6.2b design: enumerate target-specific go list -deps -json and go list -m -json all under the same offline environment; bind module path/version/sums and selected package inputs to source/build records. Reject local replacements or external inputs without explicit inventory; verify cached modules against go.sum and go mod verify, distinguish module cache integrity from immutable build inputs. Include standard library/toolchain and generated/embedded inputs in later closure stages. Test missing module, changed cache, replacement, target-specific dependency mismatch and unexpected input. No network fetching or release workflow changes without separate authorization.

### L6.2b initial selected dependency inventory (in progress)
Offline go list -deps -json succeeded for full/runtime/runtime-cloudflared (541/521/523 packages, 66 external modules each). Full go list -m -json all and go mod verify failed due to missing cached module metadata including mousetrap v1.1.0; no downloads. Added dependency_provenance.py and four passing specialist tests. Selected files hashed, main inputs bound to source inventory, module sums compared to go.sum, replacements rejected. This does not verify module contents against h1 sums, independently authenticate go list output, or prove immutable closure. Evidence /tmp/tunnel-l62b.latest; snapshot predates final test and docs. Remaining: strict path/origin and graph validation, fresh canonical capture/verify, bind build record/platform, selected module cache integrity verification and explicit full-graph blocker. Production NO-GO.

### L6.2b selected module integrity
Reviewed Go dirhash Hash1/HashDir and mod verify. Independently recomputed extracted directory h1 and cached .mod h1 against go.sum for all 66 selected external modules; fresh three-flavor capture/verify passed, six specialist tests passed. Build record digest and GOOS/GOARCH/CGO bound; missing imported package and mismatched module cache path rejected. Evidence /tmp/tunnel-l62b-integrity.latest. Full module graph and go mod verify remain blocked by absent offline metadata; no downloads. Directory and .mod integrity does not verify cached ZIP bytes, full graph, immutable inputs or authenticity of caller-supplied go list/build record. Graph check is missing-edge detection, not complete reachability. Snapshot precedes documentation. Production NO-GO; L6.2b remains open for final hardening.

### L6.2b scoped local acceptance
All three native Linux ARM64 selected package graphs (541/521/523) passed exact package directory/namespace and reachability checks. All 66 selected external modules passed independent extracted directory, cached ZIP and cached .mod h1 verification against go.sum. Eight specialist tests passed including ZIP tamper, illegal entry, unreachable package and cross-module namespace. Fresh capture/verify passed for all flavors and union module integrity. Evidence /tmp/tunnel-l62b-final.latest. Full graph and go mod verify remain blocked by missing offline metadata; no downloads. Strict ZIP policy rejects directory entries, nonregular entries, duplicate names and path aliases; this is a scoped policy, not full Go module ZIP format validation. No adversarial TOCTOU or immutable input claim; source snapshot precedes documentation. Build record/listing authenticity and full toolchain closure remain open. Production NO-GO.

### L6.2c initial Admin UI provenance
Added source-bound staging and canonical three-asset manifest helpers; three specialist tests pass. Fresh stage from 48 source entries excludes existing node_modules/dist; Corepack network disabled, PNPM 12.14.0 offline frozen install from existing /tmp store and Vite build succeeded into isolated assets. Official embedded assets unchanged. Evidence /tmp/tunnel-l62c.latest. Node actual 22.23.5 differs from pinned 22.23.3; PNPM launcher digest not complete toolchain identity. No hermetic network sandbox, store content closure, independent rebuild or Go embed binding yet. Existing production build script unchanged. Production NO-GO; L6.2c remains open.

### L6.2c dependency integrity and repeat build
Independent fresh offline frozen install/build produced all three assets byte-identical to first build and official assets. PNPM store status passed; 3781 content-addressed blobs independently SHA512 checked before/after, PNPM tree 451 entries, installed tree 4290 entries including 319 internal symlinks. Two installation metadata differences only: prunedAt, lastValidatedTimestamp and staging project path; explicit normalization comparison passed. Six specialist tests passed. Evidence /tmp/tunnel-l62c-integrity.latest. Node 22.23.5 versus pinned 22.23.3 explicitly accepted only for diagnostic local run, strict policy rejects mismatch. Store blob hashes do not independently bind package tarball SRI or SQLite index to lockfile; installed tree hashes are snapshot evidence, not independent package authenticity. No OS network sandbox, full Node runtime closure or Go embed binding yet. Production NO-GO.

### L6.2c index and embed diagnostic
Read-only PNPM v11 SQLite package_index: 126 installed package instances bound to lockfile SRI + identity keys and opaque record SHA256. MessagePack record extensions require a compatible decoder; no independent package-file mapping from index yet. 3927 installed regular files match CAS blob contents; 44 unmapped retained for classification. Native esbuild 0.21.5 matches platform package and executable CAS blob. Go list pkg/adminui EmbedFiles exactly three assets, bytes match isolated build; no new binary embed attestation. One specialist index mutation/lock mapping fixture passed. Evidence /tmp/tunnel-l62c-index.latest. PyYAML existing dependency used, no downloads. Full index decoding, generated shim classification and controlled Go build binding pending. Production NO-GO.

### L6.2c decoded index and binary embed
All 126 selected index records decoded using scoped msgpackr inline subset; 3927 indexed files, 3925 direct checks and two scoped transformations (native esbuild and lz-string executable bit). 41 generated shim declared targets resolve to indexed files, virtual lock byte-identical, two state files previously normalized. Four index specialist tests pass. Overlay test binary execution 5de5e4c2-48b6-41f5-b97c-9df2bfc2f3e7 completed exit 0; three embedded hashes match isolated generated assets. Initial inherited GOROOT failure retained; retry used offline allowlist. Evidence /tmp/tunnel-l62c-decoder.latest. Remaining: transformation fallback must not mask invalid original blob, verify actual shim commands rather than marker alone, strict decoder schema and complete file coverage, independent tarball SRI authentication unavailable, Node version mismatch, full runtime closure. Test binary is not release binary. Production NO-GO; L6.2c remains open.

### L6.2c scoped local acceptance
126 selected index records, 3927 indexed files (3925 direct, two scoped transformations), 44 generated files and exact 3971 regular-file coverage passed. Store errors cannot enter InstalledMismatch fallback. 41 shim declared targets and observed exec target/argument patterns checked; not a general shell semantic proof. Six index and six admin specialist tests passed. Prior non-script evidence reverified, isolated embed test rerun with identical three hashes, official assets unchanged. Final evidence /tmp/tunnel-l62c-close.latest (14 hashes). Scoped local closure only: Node 22.23.5 vs pinned 22.23.3, independent tarball SRI authentication, complete decoder schema/general msgpackr support, full mode equivalence, shell semantic proof, full Node runtime closure, OS network sandbox, immutable inputs and release binary binding remain gates. No downloads, production asset overwrite or release actions. Production NO-GO.

### L6.2d initial immutable input primitives
Added explicit UI environment allowlist, independent source copy, strict regular-file inventory rejecting symlink/hardlink and pre/post comparison. Four specialist tests passed. 810 source files staged, 931 inventory entries, source and stage post-verification passed. Native Linux user/mount/network namespace probe and private read-only bind mount write rejection passed. Evidence /tmp/tunnel-l62d.latest. Existing Go allowlist avoids inherited GOROOT; production UI script still inherits environment and follows links. Shared caches and toolchain trees remain mutable; namespace probe is not full build confinement (alternate paths, mount privileges, host writers and ABA remain). UI environment not yet exercised in build. No downloads or production changes. Production NO-GO; L6.2d open.

### L6.2d.2 namespace prototype
Bubblewrap private user/mount/PID/network sandbox, read-only source/toolchain/modules, writable isolated cache/output and tmpfs, explicit Go environment. Background build 644cbfc4-d8ab-4108-80d6-5fde950acb6b completed exit 0 but runtime linked flavor missing; corrected with L6.2a linker flags, separate linked build and native version/metadata checks passed. Stage post-integrity passed. Capability sets zero, remount rejected, original host paths absent, socket connect errno 101. Nested user namespace remains allowed in diagnostic sandbox; capability drop alone insufficient. External writer fixture detects persistent mutation but demonstrates host backing bytes remain mutable. Two specialist tests passed. Evidence /tmp/tunnel-l62d2.latest. Shared toolchain/module mounts not immutable, no full closure, no nested namespace denial or ABA protection; L6.2d.2 open, production NO-GO.

### L6.2d.2 seccomp prototype verification
Seccomp-enabled fresh-cache runtime build f8715bb2-1453-4c1a-9a0b-3a548dd1a241 exit 0; native version, metadata and stage post-integrity passed. Native ARM64 libseccomp filter denies namespace flags, clone3 returns ENOSYS, mount APIs denied; all eight flag probes and child inheritance passed. Added run_filtered fail-closed wrapper, mocked export failure and empty filter prevented subprocess launch. Existing successful build used manual filter insertion; wrapper end-to-end build pending. Read-only ext4/verity capability inspection only, no enablement. Evidence /tmp/tunnel-l62d2-seccomp.latest. Host writer/ABA, full ABI coverage, general syscall confinement and immutable toolchain/module snapshots remain open. Production NO-GO.

### L6.2d.2 integrated wrapper and verity feasibility
Fresh-cache run_filtered runtime build 8c80f76d-5fae-40bb-82b2-4429a4a14c40 exit 0; version, metadata and source stage post-integrity passed. Actual malformed BPF rejected by bubblewrap (exit 1), no payload output. Native fs-verity ioctl fixture compiled using local Linux header; enable returned EOPNOTSUPP on /dev/sda1 ext4, exit 2. Measure, write denial and replacement tests therefore not executed. No filesystem configuration changes. Evidence /tmp/tunnel-l62d2-wrapper.latest. Native ARM64 only; complete ABI validation pending. Directory entry replacement and ABA remain unresolved; even supported fs-verity would protect inode content rather than pathname binding. Production NO-GO, L6.2d.2 open.

### L6.2d.2 sealed image feasibility
Existing mksquashfs generated isolated fixture. Native memfd all four seals set; pwrite, grow and shrink denied, child inherited FD write denied, source mutation and original image pathname replacement did not change sealed bytes. Private user/mount/network namespace squashfs loop mount failed exit 32 (loop setup); no squashfuse or mkfs.erofs found. No global filesystem configuration changed. Native ARM64 header ABI fixture passed audit arch c00000b7, seccomp_data offsets 0/4/16 size64, clone220 clone3 435 unshare97 setns268. Evidence /tmp/tunnel-l62d2-sealed.latest. Sealed image bytes only, not mounted build closure or full ABA protection; ABI fixture not exhaustive. L6.2d.2 open, production NO-GO.

### L6.2d.2 FUSE sealed input feasibility
Existing fusermount/fusermount3 and libfuse3 runtime available; development headers and cached Go FUSE module not found in scoped search. Private user/mount/network namespace native FUSE mount passed. Independent raw Linux FUSE protocol single-file fixture served main.go solely via sealed memfd pread; source mutation, pathname replacement and restoration did not change mounted reads; direct memfd write and mounted write rejected. Evidence /tmp/tunnel-l62d2-fuse.latest. Fixture only, not production implementation or actual compiler build; no readdir/full tree, daemon confinement or hostile same-UID process protection, full ABA proof pending. No downloads or global configuration changes. L6.2d.2 open, production NO-GO.

### L6.2d.2 independent FUSE daemon
Original threaded fixture cb4a4552-d078-45e1-9cbf-417cda7e49b7 blocked in kernel_clone/request_wait_answer; authorized targeted SIGKILL, parent exit137, child1514101 remained D state with private mount cleanup unverified. Preserved deadlock evidence. Independent forked daemon fixture fresh-cache Go module build exit0, binary SEALED_BUILD_PASS after original source mutation, explicit unmount and waitpid returned. Four unit tests pass including manifest digest/mode mismatch, short and inconsistent protocol header, resource limits and links. Evidence /tmp/tunnel-l62d2-process.latest. Manifest expected map optional; complete canonical source binding, daemon supervisor/failure cleanup, bounded request processing and hostile host boundary remain pending. No global filesystem changes. L6.2d.2 open, production NO-GO.

### L6.2d.2 supervisor prototype
Verified sole mountinfo association PID1514101 mount1630 device0:66 old fixture, aborted only connection66; PID and connection disappeared, connection54 preserved. Snapshot now requires canonical JSON file digest/mode map, rejects mismatch, indexed directory children and strict lookup framing. Four unit tests pass. Added private namespace forked daemon context supervisor; normal read/unmount and SIGKILL daemon cleanup fixture passed. Evidence /tmp/tunnel-l62d2-supervisor.latest. Canonical map not yet full source_provenance schema binding; supervisor does not monitor compiler or propagate unexpected daemon exit, cleanup error handling and bounded reap incomplete, no hardened daemon confinement or integrated runtime build. L6.2d.2 open, production NO-GO.

### L6.2d.2 runtime integration evidence
Runtime FUSE-backed source build a4de965b-ea4c-4daf-918e-9dec766f7dcc exit0, 44.175s, source script hashes verified, native metadata linux/arm64 Go1.27.5 runtime, binary SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a, stderr empty, mount and connection cleanup verified. Evidence /tmp/tunnel-l62d2-runtime.latest. Subsequent shared filtered_command refactor and actual isolated compiler exit7/daemon SIGKILL fault fixture pass, unit tests 4+2 pass, evidence /tmp/tunnel-l62d2-fault.latest. Runtime binary predates refactor. Fault fixture uses shell exit rather than compiler and early daemon death rather than active compiler fault. Daemon dedicated seccomp, full bounded shutdown, expanded protocol/resource fixtures, final integrated rerun and toolchain/cache immutability pending. L6.2d.2 open, production NO-GO.

### L6.2d.2 final runtime and policy evidence
Final integrated runtime build 2f968b53-b2c3-43d4-87ab-cfaf3db44d7c exit0 39.325s, source hashes5/5, native metadata verified, binary byte-identical to prior build SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a. Dedicated daemon default-deny filter isolated probe denies open/socket/fork; actual Go invalid source compiler failure, live Go process daemon SIGKILL, stopped daemon shutdown deadline fixtures pass. Evidence /tmp/tunnel-l62d2-final.latest and /tmp/tunnel-l62d2-policy.latest. Existing connection54 preserved. Five protocol unit tests pass. Active Go process fixture confirms Popen alive but not compiler subprocess entry; direct mounted fixture not supervised_build. FD close implementation exercised by successful build but exact FD set not independently measured. Reap deadline tested, kernel unmount and all cleanup not hard bounded. Source snapshot predates test-only edit; toolchain/cache remain mutable host bind mounts. L6.2d.2 remains open for deterministic compiler entry, supervisor failure fixture and FD policy verification; production NO-GO.

### L6.2d.2 scoped local acceptance / L6.2d.3 plan
Actual supervised_build invalid Go source failure and deterministic non-version compile invocation toolexec wrapper barrier daemon SIGKILL pass; barrier precedes compiler executable entry, not internal compiler execution. Independent daemon fd directory lists exactly 3 and 5; targets not independently resolved. Mount cleanup and connection54 preservation verified. Final protocol/executor unit tests 5+2 pass. Final build source hashes5/5; historical evidence audit preserved at /tmp/tunnel-l62d2-close.latest (audit.json): all historical non-script evidence matched, eight historical mutable script references differ after subsequent edits; no claim of historical source reconstruction. Current close evidence12/12. Scoped local source-only sandbox prototype accepted, not production hardened: unmount/kernel waits not hard bounded, cleanup error precedence and late daemon exit race remain, FUSE protocol subset/stateless handles, mutable metadata and directory capture limitations, native ARM64 only, host toolchain/module backing mutable. No release gate. L6.2d.3 next: inventory Go distribution including compiler/linker/stdlib, Node executable/runtime shared libraries and PNPM distribution; resolve symlink and executable policies, bind exact manifests, design sealed or independently protected toolchain storage with explicit size budgets, test replacement/ABA and actual isolated builds. L6.2d.4 dependency cache isolation remains separate. Production NO-GO.

### L6.2d.3a Go distribution inventory (initial)
Native Go1.27.5 linux/arm64 GOROOT canonical inventory capture and independent verification passed: 12105 regular files,1382 directories,221814780 logical bytes,12 owner-executable files, no symlinks/hardlinks. Ten required native tools ELF64 AArch64 no INTERP/NEEDED per readelf; other executable files not ELF-audited. Runtime offline go list selected 231 standard packages,1323 files,13730628 bytes; ten tools87428282 bytes; union101158910 bytes, not complete runtime closure (configuration, tool subprocesses, implicit reads and other flavors pending). Three negative tests pass. Evidence /tmp/tunnel-l62d3a.latest. Inventory uses two-pass comparison, not atomic or signed origin; GVM launcher separately hashed, actual GOROOT binary selected. Full distribution exceeds source64MiB/10000-entry limits. Prefer separate explicit toolchain budget and full distribution sealing over unproven minimal closure; assess memory/storage and executable semantics before implementation. L6.2d.3a open for exact ELF parser, version binding, remaining executable classification and multi-flavor closure. Production NO-GO.

### L6.2d.3a scoped local acceptance
Go1.27.5 VERSION and actual native launcher version match. Direct ELF64 little-endian AArch64 ET_EXEC header/program-header parser checks bounds, executable entry, rejects PT_INTERP/PT_DYNAMIC; ten native tools pass. Two remaining executable wasm scripts classified /usr/bin/env bash, outside native build scope. Canonical capture/verify pass. Offline standard selected closure full234 packages/1350 files/14108393 bytes; runtime and runtime-cloudflared each231/1323/13730628; union1350. Five negative/unit tests pass. Actual full GOROOT sealed memfd FUSE fixture 222781569 bytes incl966789 metadata,13488 entries, four seals, native go/compile/link version execution and mount cleanup pass, candidate limits256MiB/20000 entries only fixture. Evidence /tmp/tunnel-l62d3a-final.latest. Scoped local inventory/feasibility accepted; no actual compiler build from sealed GOROOT yet, no atomic or authenticated distribution receipt, ELF parser is static native subset not general dynamic dependency resolver, version execution trusts installed launcher, selected stdlib inputs not complete read closure, no RSS/concurrency cap or directory/full mode binding proof. d.3b next Node executable/ELF interpreter/shared libraries and runtime closure. Production NO-GO.

### L6.2d.3b initial Node startup closure
NVM Node22.23.5 actual vs project pin22.23.3 mismatch retained. NVM prefix707MiB includes unrelated global tools, not clean distribution. Node122295568 bytes; loader --list with empty env and readelf recursive DT_NEEDED closure seven libraries4699856 bytes, no RPATH/RUNPATH, resolved paths and hashes captured and independently verified. Canonical node startup manifest /tmp/tunnel-l62d3b.latest. Rollup ARM64 GNU addon observed in existing adminui node_modules, readelf and hash saved; not loaded or full addon closure. strace startup Intl/crypto/TLS probe identifies ld.so.cache, openssl.cnf, UTC zoneinfo and proc/cgroup inputs. Three negative tests pass. Readelf text parser and host loader resolution diagnostic only, symlink chain not fully bound, no sealed dynamic loader execution, no full distribution or actual UI build trace, no strict pin acceptance. Next stage isolate explicit loader --inhibit-cache --library-path, bind exact symlink topology and data policy, verify addon load and negative cases. L6.2d.3b open; production NO-GO.

### L6.2d.3b sealed startup diagnostic
Direct ELF64 AArch64 program-header/dynamic-table parser, symlink chain recording and strict pin rejection implemented. Actual22.23.5 vs pin22.23.3 explicitly diagnostic. Canonical capture/verify passed. Private FUSE sealed snapshot 11 files128812957 payload bytes (Node, seven libraries, Rollup addon, UTC, OpenSSL config), candidate160MiB. Explicit loader --inhibit-cache --library-path /closure/lib resolves all seven libraries inside snapshot; no host /lib or ld.so.cache; missing search directory fails. Intl UTC, crypto52, TLS116 roots, Rollup addon six exports loaded. Six unit tests pass; 11 evidence hashes verified /tmp/tunnel-l62d3b-sealed.latest; connection54 preserved. Runtime data policy is fixture-specific, not complete traced allowlist: OpenSSL config includes not independently resolved, proc/dev remain kernel inputs, no actual UI build, no individual missing-library or sealed replacement fixture, no full dynamic ELF adversarial coverage. Pin policy currently helper not mandatory executor gate. d.3b remains open for final negative fixtures and policy binding; production NO-GO.

### L6.2d.3b scoped local acceptance
Scoped node_executor command construction rejects pin mismatch by default; explicit diagnostic override only. Config policy rejects host OpenSSL configuration variable references, includes and module directives conservatively; fixture uses sealed explicit empty diagnostic config, effective-inputs.json binds bytes. Seven individual missing library failures, staged libc replacement/restore with sealed SHA256 unchanged, Rollup xxhashBase16 actual invocation pass. Eight unit tests including dynamic bounds/tags/string table and config policy pass. Mount cleanup and connection54 preserved. Evidence /tmp/tunnel-l62d3b-close.latest with script copies; previous sealed evidence test script hash differs after added tests. Scoped startup/loader feasibility accepted, not production executor: manifest supplied by caller, no mandatory full snapshot binding in command helper, config lexical subset not general parser, no full runtime data trace or actual UI build, actual Node22.23.5 differs from pin22.23.3. d.3c next inventory Corepack/PNPM cached distribution, native executable dependencies, package manager pin and integrity, offline launch closure, symlink and shell launch policy, distinguish store/dependency closure d.4. Production NO-GO.

### L6.2d.3c initial cached distribution inventory
PNPM12.14.0 and Corepack0.36.0 canonical inventories captured and independently verified (550/58 entries,48391782/607299 logical bytes). Pin and .corepack receipt agree, not independent tarball/native download integrity proof. Native AArch64 dynamic ELF has six direct dependencies already in Node startup closure, no RPATH/RUNPATH. Executable shebang classification recorded; shell/python/pwsh and shebang-less placeholders not full interpreter closure. Host direct native and Corepack offline version probes pass. Three negative unit tests pass. Combined sealed Node/PNPM/Corepack private namespace probe execution 02517037-aa84-4bff-8fc6-3c170b88ac61 pending, evidence /tmp/tunnel-l62d3c.latest, initial evidence includes script copies. No dependency store changes. d.3c remains open; production NO-GO.

### L6.2d.3c offline resolution investigation
Original sealed invocation execution 02517037-aa84-4bff-8fc6-3c170b88ac61 still running at inspection; native and Node bootstrap exit0 version12.14.0 but both attempted registry metadata resolution and emitted DNS failure warnings. Corepack final result pending; do not restart original. Independent offline config probe npm_config_offline=true in private network namespace execution 6d4fd7d1-307a-493a-a5d1-c4abfff251e4 pending, evidence /tmp/tunnel-l62d3c-policy.latest. Shell interpreter canonical records for /bin/sh -> /usr/bin/dash and /usr/bin/env, both AArch64 dynamic ELF requiring libc and loader already in Node closure. Native downloader source verifies registry signature and tarball integrity then removes temporary tarball; no independent retained native origin receipt found. Native SHA256 and receipt/downloader hashes saved. No offline fix accepted yet; missing native, host fallback, replacement and sealed shell fixtures pending. Production NO-GO.

### L6.2d.3c completed initial probes
Both original executions 02517037-aa84-4bff-8fc6-3c170b88ac61 and 6d4fd7d1-307a-493a-a5d1-c4abfff251e4 completed exit0; all three sealed invocations and npm_config_offline=true returned12.14.0 but attempted registry metadata DNS resolution, offline gate failed. Independent candidate PNPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS=false probe a83d8130-f552-4843-aa81-ec81599f2e5b pending; not accepted. No original rerun. Existing FUSE connection54 preserved. Sealed shell, missing native, fallback and replacement still pending.

### L6.2d.3c offline switching correction
Execution a83d8130-f552-4843-aa81-ec81599f2e5b exit0 but PNPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS=false still emits registry DNS warning. Actual --pm-on-fail=ignore passes native probe and three sealed native/Node/Corepack invocations with exact version12.14.0 and empty stderr. Scoped pnpm_executor.validate checks caller-supplied canonical manifest, project pin, expected file hashes and native hash binding before fixture invocation. Sealed dash/env execution, host /usr/lib absent, staged native replacement/restore hash stable, missing native bootstrap exits1 offline download refusal. Evidence /tmp/tunnel-l62d3c-fixed.latest with script copies. No syscall network trace yet, no mandatory command wrapper, complete expected map/schema/mode binding or upstream native receipt, no full shell utility closure or actual UI build. d.3c remains open for final executor negative fixtures and review. Production NO-GO.

### L6.2d.3c scoped local acceptance
Version-only run_version entry validates canonical top-level schema, project pin, exact regular file set, normalized sealed modes, SHA256 and full PNPM/Corepack file maps before fixed invocation with --pm-on-fail=ignore. Three actual sealed invocations pass exact12.14.0, empty stderr; strace -f network traces native11/node37/corepack41 lines, no AF_INET/AF_INET6 observed, local NETLINK activity only for network sends. Four negative cases reject pin, schema and two expected file-set mismatches (not independent physical missing/unexpected fixtures). Prior actual missing native, shell and replacement fixtures retained. Evidence /tmp/tunnel-l62d3c-close.latest 15 hashes; connection54 preserved. Scoped version probe accepted, not general non-bypassable production executor: trusted caller supplies manifests/mount, no authenticated receipt, directory topology not fully bound, no actual UI build or full shell utility closure. d.3d next unified sealed storage, separate budgets, manifest binding, lifecycle and resource limits; production NO-GO.

### L6.2d.3d.1 unified storage planning
Added scripts/toolchain_storage.py plan and thread-safe Budget/Lease primitives; six tests pass for dedup, group/global limits, invalid paths, digest size/ancestor conflicts, exception/idempotent release and concurrent reservation. Historical Go/UI manifests yield 12105/519 files, logical221814780/177960844 bytes, 12348 unique blobs398112285 bytes, dedup saving1663339, canonical plan3609569 bytes. Candidate group256/224MiB global480MiB; planning counts logical group bytes and unique payload plus plan JSON, not actual memfd metadata/RSS. Evidence /tmp/tunnel-l62d3d1.latest seven hashes with script copies. UI sizes from retained stage, not fresh hash verification; directory topology and origin manifest digest binding pending. Plan does not yet deduplicate actual FUSE bytes.
Storage contract: reserve before allocation, charge actual sealed bytes including metadata, release only after final daemon/consumer and FD close; no sharing mutable path or unverified blob; digest/size verified on ingestion, per-view mode independent; owner holds snapshot, borrowers explicit scoped leases, reject new borrowers after closing, executor accepts only live verified mount handle and bound manifest, failure cleanup in reverse order. Global budget must include concurrent construction and retired live generations; no claim of RSS cap. Existing Snapshot metadata mutable, close non-idempotent, walk errors ignored; supervisor unmount failure can skip cleanup, daemon readiness/join and hard kernel deadlines incomplete; seccomp native allowlist not FD-specific. d.3d.2 next actual dedup sealed storage and reservation transfer; d.3d.3 lifecycle; d.3d.4 executor binding; d.3d.5 cleanup/accounting; d.3d.6 integrated acceptance. Production NO-GO.

### L6.2d.3d.2 initial sealed blob implementation
SealedStore streams 1MiB chunks, verifies each file digest/size/owner executable and fstat identity, writes unique blobs once, records view paths, directory names, origin raw SHA256 and offsets in sealed metadata. Actual Go/UI combined store 402808581 bytes including 4696296 metadata, unique payload398112285, reservation equals fstat size, seals15, read Go VERSION and close budget0. One compound fixture passes replacement, digest rejection, write seal, idempotent close, concurrent construction/close and capacity rejection. Evidence /tmp/tunnel-l62d3d2.latest eleven hashes with script copies. Not yet FUSE-backed: read helper parses metadata each call and returns entire file; mutable Python metadata, no borrower lifetime or transfer token, origin digest not independently validated against group projection, directory topology captured rather than independently expected, no dirfd traversal defense or post-walk topology check. Candidate global480MiB includes actual memfd bytes but not heap/page overhead; group limits logical payload only. Reservation held during ingestion and owner lifetime, not separate transfer API. d.3d.2 remains open for hardening and FUSE adapter before lifecycle stage. Production NO-GO.

### L6.2d.3d.2 scoped local acceptance
Actual unified StoreFuse mount in private namespace reads Go VERSION/bin/go and UI bin/node with expected hashes and executable modes. Same memfd402808581 bytes, seals15, budget exact then0, connection54 preserved. Added lease transfer, bounded read128KiB, read-only metadata property, tuple/mappingproxy FUSE indexes, component-wise DirFD O_NOFOLLOW open, optional expected directory comparison, explicit Go/UI origin projection check in acceptance caller. Twelve tests pass (6+1+5); evidence /tmp/tunnel-l62d3d2-fuse.latest 22 hashes with source copies. Scoped storage/FUSE feasibility accepted. Remaining: origin binding and expected topology optional/caller-enforced, UI origin omits sizes (verified at ingestion), topology historical not independent trusted source, root descriptors not held across entire ingestion, no postwalk topology check, Python attributes reassignable, borrowed FUSE descriptor lifetime caller-managed, no daemon join/cleanup hardening or production executor binding. d.3d.3 next owner/borrower state machine and mount lifecycle; production NO-GO.

### L6.2d.3d.3 initial lifecycle implementation
Owner ACTIVE/CLOSING/CLOSED, generation equality admission, borrower count, deferred close and mount lease; three deterministic unit tests active borrower, retired reservation and concurrent close pass. Supervisor readiness pipe after seccomp, two-second readiness wait, unmount failure no longer immediately skips FD close/join. Actual private FUSE normal/crash/SIGSTOP deadline fixtures pass, elapsed .015/.015/2.022s, joined and budget0. Evidence /tmp/tunnel-l62d3d3.latest 14 hashes with script copies. Remaining critical gaps: crash fixture verifies cleanup not error propagation; readiness is daemon policy readiness not kernel INIT completion; unmount failure not fault-injected; if daemon cannot join, mount_owner currently releases borrower on exception, must retain reservation/quarantine until confirmed join; generation IDs caller supplied, no manager ABA fencing, direct store close bypass remains. No hard bound on kernel mount/unmount, no full regression yet. d.3d.3 open, production NO-GO.

### L6.2d.3d.3 quarantine and readiness hardening
Added CleanupPending with explicit nonblocking reap, Owner quarantine retains mount borrower, Manager opaque generation tokens, store ownership claim rejects public direct close, FUSE INIT reply readiness. Actual normal/crash/deadline fixtures pass (.015/.006/2.025s), crash observed via waitid barrier and propagated at context exit; join and budget0. Seven suites 26 tests pass (4+3+6+1+5+5+2). Join pending and unmount retry tests are injected mocks, not actual supervisor syscall failure; unmount test covers CleanupPending.reap only. Remaining issues: reap currently calls close even for active owner and concurrent reap can race; pending unmount retry may block and path identity not fenced; waitpid/kill unexpected exceptions can bypass quarantine; manager doesn't retain retired owner registry, no automatic reaper; public Python internals still bypassable; no full real build regression. d.3d.3 remains open. Evidence /tmp/tunnel-l62d3d3-hard.latest 39 hashes, source copies. Production NO-GO.

### L6.2d.3d.3 final candidate, gate pending
Manager retains retired owners and serializes explicit reap; active owner no longer closed by reap. Mount namespace inode/mountinfo ID comparison before detach, unexpected join/kill exceptions retain CleanupPending. Actual normal/crash/deadline fixtures pass. Seven suites 29 tests pass, including concurrent manager reaping, active preservation and mocked mount identity mismatch. Remaining: check-to-unmount race (not atomic), supervisor syscall failure injection still incomplete, pending reap exceptions may delay other owners, no automatic reaper, actual build uses sealed source with read-only host toolchain/module mounts rather than unified sealed toolchain. Build execution 7df1b107-d052-48a8-8250-020ab0cd29c9 running; do not duplicate. Evidence /tmp/tunnel-l62d3d3-close.latest partial manifest. d.3d.3 open; production NO-GO.

### L6.2d.3d.3 scoped local closure
Execution 7df1b107-d052-48a8-8250-020ab0cd29c9 completed0 in39.230s. Sealed source runtime build with read-only host Go/modules, binary SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a, version0.0.23 full HEAD3768a3da30447a4f66972ac93b304f0ed1f909ea, go1.27.5 linux arm64 v8.0 CGO0 flags expected. Captured source manifest SHA256 71af46afd16cbe9b8a91f6b46c911ac3abf5ef60591a2850afd88d71e83c3f0c, all832 staged file hashes verified (not current mutable tree). Actual private FUSE supervisor unmount return failure and waitpid exception injection both retain quarantine and reservation then reap to zero; first fixture attempt failed readiness due overly broad CDLL mock, retained red evidence, corrected mock delegates non-libc libraries, both pass. 29 unit tests and three prior actual fixtures pass; 39 partial+20 final evidence hashes verified, connection54 preserved. Scoped cooperative private namespace lifecycle gate closed; mount ID check-to-unmount TOCTOU not atomic, reaper explicit not autonomous, unexpected reap errors can delay others, no hostile Python caller or hard kernel deadline guarantee, unified sealed toolchain build pending. d.3d.4 next mandatory executor binding. Production NO-GO.

### L6.2d.3d.4 initial unified executor
scripts/unified_executor.py run uses manager generation admission, SHA256 of sealed metadata, mount lease, fixed version-probe commands, private bwrap namespace and existing seccomp filter. Actual unified Go/Node/PNPM native/Corepack probes return go1.27.5 linux/arm64, v22.23.5, 12.14.0, 12.14.0; final budget0, connection54 preserved. Four unit tests pass stale generation, digest mismatch, invalid version path, mocked cancellation/crash process cleanup. Evidence /tmp/tunnel-l62d3d4.latest 16 hashes with source copies. Open: caller-supplied digest/version not yet bound to trusted origin policy, Node pin diagnostic not explicit in API, output versions not independently checked, raw private command helper and legacy executors remain callable, mount target caller-controlled, no actual active cancellation/crash fixture, subprocess cleanup failure not quarantined, no full build or syscall trace. Scope cooperative version probes only; production NO-GO.

### L6.2d.3d.4 policy prototype
ExecutorManager provisions expected digest and version policy, explicit Node diagnostic override, fixed command admission and temporary mount target; checks exact output. Four actual unified version probes under strace completed0 (execution 0c814373-8fc6-424d-becc-57c3140ac4a7), budget0, connection54 preserved. Trace496 lines network/execve includes host Python startup and sealed Go telemetry subprocess; sealed executable paths observed, not full file-open/library fallback proof. Seven unit tests pass. Evidence /tmp/tunnel-l62d3d4-policy.latest 19 hashes. Trusted provisioning still caller-supplied, actual test digest derived from store, no independent authority; legacy run callable, process cleanup quarantine and real active cancellation/crash barriers not implemented. TemporaryDirectory cleanup on quarantine needs explicit retention. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 process quarantine candidate
Added ProcessPending, deferred owner borrower retention on kill/wait exception, explicit mount directory retention and manager reap, cooperative legacy run admission flag. Nine unit tests pass, including direct default legacy denial and mocked pending poll. Evidence /tmp/tunnel-l62d3d4-quarantine.latest 15 partial hashes. Full openat/openat2/network/execve trace running execution 517d357e-0b99-412b-9071-7eef32c23e05; do not duplicate. Remaining: independent authority and actual active cancellation/crash fixtures not implemented; admission flag bypassable; process group descendants not proven gone by poll; retained pipes need explicit close on deferred reap; owner replacement race in target retention and borrow acquisition needs correction; actual cleanup failure injection pending. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 deferred reap refinement
ProcessPending now checks leader exit and process group absence before closing deferred stdout/stderr; manager install/close serialized with execute/reap to avoid replacement target attribution race in cooperative API. Nine unit tests pass, evidence /tmp/tunnel-l62d3d4-reap.latest 13 hashes. Group absence is not descendant proof (setsid escape/PID reuse), normal cleanup path still needs group check, deferred kill retry absent. Independent authority and actual active fixtures remain open. Existing full trace execution 517d357e-0b99-412b-9071-7eef32c23e05 still running at inspection, trace16MiB, sealed Go exec observed; no duplicate launch. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 trace stall and authority loader
Execution 517d357e-0b99-412b-9071-7eef32c23e05 running, trace16139101 bytes stopped at sealed Go execve; strace1668913 request_wait_answer, bwrap1669159 do_wait, Go1669160 ptrace_stop. Suspected tracer/FUSE deadlock, not proven. Connections54 and66 observed; no termination or duplicate. Diagnostic evidence /tmp/tunnel-l62d3d4-trace-diagnosis.latest. Added executor_authority.py canonical read-only policy loader with externally supplied SHA256 pin, strict schema/version and nofollow; ExecutorManager.from_authority; one test passes positive, wrong digest, writable file. This is a provisioning interface, not an independently established trust root; direct constructor still callable. Actual cancellation/crash/cleanup fixtures and containment remain open. Production NO-GO. Recommend authorize targeted tracer detach/cleanup after identity verification, then trace only sandbox child with FUSE daemon outside traced process tree.

### L6.2d.3d.4 targeted trace recovery
Authorized cleanup verified parent tree and mountinfo device0:66 in tracer and sandbox; aborted only connection66 and SIGINT tracer. Execution 517d357e-0b99-412b-9071-7eef32c23e05 failed1 as expected, all seven tracked PIDs absent, connection54 preserved. Executor-only strace option now wraps bwrap after FUSE mount; actual four probes pass, budget0, 562 trace lines, no AF_INET matches, Node sealed libc/libstdc++ opens observed; host bwrap loader opens host libc before sandbox, not a complete file access policy proof. Evidence /tmp/tunnel-l62d3d4-childtrace.latest; ten unit tests pass. Trace path trusted diagnostic caller only. Actual active cancellation/crash/cleanup fixtures, independent trust root, normal/deferred containment consistency still open. Production NO-GO.

### L6.2d.3d.4 active fault fixtures
executor_active_fixture.py runs real private namespace sealed store/FUSE mount and actual host test child with marker barrier; launch is substituted (not actual sandbox toolchain command), cleanup wait failure injected. Cancellation, daemon SIGKILL, ProcessPending all pass, final budget0 and child exited, deferred target removed. Evidence /tmp/tunnel-l62d3d4-active.latest, 21 hashes, ten unit tests pass, connection54 preserved. Remaining actual sandbox workload barrier, normal/deferred containment consistency, independent trust root and complete file access allowlist. Production NO-GO, d.3d.4 open.

### L6.2d.3d.4 trace allowlist candidate
Added GOTELEMETRY=off and NODE_DISABLE_COMPILE_CACHE=1, trace_allowlist.py and three negative/positive tests. Actual four sealed version probes pass, budget0, connection54 preserved; 72 successful post-sealed-exec opens, zero candidate violations, 13 unit tests pass, 28 evidence hashes /tmp/tunnel-l62d3d4-allowlist.latest. Node compile cache absent in observed trace; Go telemetry still writes and spawns child, setting ineffective. Validator is observational, broad /proc and /tmp prefixes, not PID-aware, incomplete syscall/unfinished line coverage, not enforcement. Actual sandbox barrier, containment consistency and independent authority mandatory binding remain open. Production NO-GO.

### L6.2d.3d.4 telemetry mode fix
Go1.27.5 actual vendored telemetry dir.go Mode reads mode file, missing defaults local; GOTELEMETRY is non-settable. Executor uses XDG_CONFIG_HOME=/policy and bwrap ro-bind-data off mode file from temporary FD, retains Node disable cache. Four actual sealed probes pass, no observed telemetry writes/child or Node compile cache, 67 successful post-exec opens zero candidate violations, 13 unit tests pass. Evidence /tmp/tunnel-l62d3d4-telemetry.latest 29 hashes including actual source. Policy FD is temporary trusted supervisor input, not sealed store. PID-aware parsing, exact allowlist, actual sandbox barrier, containment consistency, mandatory independent authority remain open. Production NO-GO.

### L6.2d.3d.4 trace reconstruction
Per-PID unfinished/resumed reconstruction, exact observed file/exec allowlist for pinned PNPM12.14.0, reject unmatched/pending and non-read opens except dev/null. Historical four telemetry-fixed traces copied and re-audited: initial Corepack /proc/version_signature violation retained, explicitly admitted as kernel version information, final 67 successful opens zero violations. Five parser tests, 15 total unit tests pass. Evidence /tmp/tunnel-l62d3d4-parser.latest 25 hashes. Still global post-first-exec boundary, not full PID lineage; no full syscall coverage or enforcement. Telemetry manifest binding, actual sandbox barrier, containment consistency and independent mandatory authority remain open. Production NO-GO.

### L6.2d.3d.4 telemetry authority binding candidate
Authority schema requires telemetry_sha256 matching off; executor checks digest before command admission. Four actual unified probes via from_authority pass, budget0; 15 unit tests pass. Evidence /tmp/tunnel-l62d3d4-binding.latest. Test policy generated from current store digest, not independent deployment authority; direct constructor can supply same digest, raw run remains callable. No new containment or sandbox barrier or PID lineage implementation in this round. Production NO-GO, d.3d.4 open.

### L6.2d.3d.4 actual sandbox active barrier
executor_active_fixture.py now stages scoped sealed Node binary/libs/project metadata, real bwrap and real Popen, test-only Node script emits ACTIVE then remains live. Cancellation, daemon SIGKILL with waitid WNOWAIT exit barrier, injected proc.wait failure all pass and release budget. Initial crash classification race preserved; deterministic daemon exit barrier added to fixture, not a production race fix. Evidence /tmp/tunnel-l62d3d4-sandbox-retry.latest. Scoped subset store and caller-derived digest, not full independent authority. Normal/deferred containment consistency and PID lineage remain open. Production NO-GO.

### L6.2d.3d.4 bounded process containment candidate (2026-12-20)

Post-communicate daemon waitid recheck; shared normal/deferred group absence check with 500 ms bounded polling, atomic retained owner lease, original fault classification preserved with ProcessPending cause. Actual sealed Node/bwrap cancellation, daemon crash and injected wait failure passed; real leader exit and remaining sleeping descendant fixtures passed. Scoped unit suite 18/18, fixture exit 0. Evidence: /tmp/tunnel-l62d3d4-recovery.2A65UXNz (15 SHA-256 entries verified). Earlier failed attempt retained separately. Group diagnostics record PID/state/PPID/PGID/SID/start time. No signal after leader reap. Group absence is not hostile descendant containment or PID lineage proof; cleanup failure remains injected. Independent authority, admission bypass, lineage and integrated regression remain OPEN; production NO-GO.

### L6.2d.3d.4 historical authority admission candidate (2026-12-20)

Public constructor and legacy run (including _admitted=True) reject; factory compares loaded policy to fixed historical diagnostic policy. Install checks pinned historical metadata digest and Go/UI origin digests. Scoped unit tests 18/18; actual Go, Node, PNPM, Corepack probes all passed and storage RELEASED. Evidence /tmp/tunnel-l62d3d4-authority.4j9qHZMm. Historical anchors are local evidence, not externally signed production authority. Private Python plumbing remains callable by trusted in-process code; subset fault fixture explicitly uses private configuration and is not authority acceptance. Node pin mismatch diagnostic only. PID lineage and integrated regression remain OPEN; production NO-GO.

### L6.2d.3d.4 PID lineage candidate (2026-12-20)

Trace includes clone/clone3/fork/vfork/execveat/exit and strace PID namespace decoding. Reconstruct unfinished/resumed at syscall start; parent mapping, inherited per-PID sealed state, unknown/retired PID rejection, successful unapproved exec rejection. Four actual probes and five process fault/containment fixtures passed; 67 opens, zero audit violations. Evidence /tmp/tunnel-l62d3d4-lineage-decode.S3xIetT6. Observational only: PID reuse rejected conservatively, namespace decode missing can cause rejection, syscall-start ordering is not full causal proof, no runtime enforcement. Integrated acceptance remains OPEN; production NO-GO.

### L6.2d.3d.4 integrated regression candidate (2026-12-20)

Nested PID namespace missing translation rejected, retired PID reuse rejected, interleaved trace and multiple pending cross-generation lease fixtures added. Scoped tests 26/26; four actual probes and five fault/containment fixtures rerun. Full Python discovery 137 tests, 1 failure (prepare_sbom_source legacy import), 1 import error (zstandard missing); no skips added. Evidence /tmp/tunnel-l62d3d4-integrated.WKHJHK1Z. Full gate OPEN pending diagnosis; production NO-GO. Namespace inference is scoped to observed clone flags/decoded returns, not a general kernel lineage proof.

### L6.2d.3d.4 scoped local acceptance CLOSED (2026-12-20)

Full Python unittest discovery 136/136, zero failures/errors, exit 0, 5.583s, isolated Python 3.11.4 with zstandard 0.23.0, PyYAML 6.0.3 and msgpack 1.0.7. Baseline HEAD fixture reproduced contradictory identical LEGACY/CANONICAL constants; corrected synthetic legacy fixture only. Initial discovery counted a failed import placeholder, not an additional test. No skips or timeout increases. Final evidence /tmp/tunnel-l62d3d4-final.mFK8XpyS; integrated actual four probes, five fault fixtures, 67 successful opens/zero audit violations and 55 verified hashes at /tmp/tunnel-l62d3d4-integrated.WKHJHK1Z. Local diagnostic scope only; historical pins are not externally signed authority, trace is observational, hostile descendant containment not proven, Node pin mismatch diagnostic only. Production NO-GO; next L6.2d.3d.5 accounting. No commit/push/restart.

### L6.2d.3d.5 accounting candidate (2026-12-20)

Reservation ledger, atomic budget snapshot, stable lease transfer identity, owner accounting UUID, active/retired/quarantined classification and shared capacity contention fixtures implemented. Full Python discovery 138/138; actual four historical pinned probes and five fault fixtures pass. Evidence /tmp/tunnel-l62d3d5-accounting.tZmwS67z. 480 MiB serialized storage limit unchanged; metadata digest unchanged. Accounting covers charged serialized memfd bytes, not RSS, kernel/FUSE overhead or independent Budget instances. Owner accounting UUID is diagnostic, not admission token. Further failure injection and integrated accounting snapshots pending; stage OPEN, production NO-GO.

### L6.2d.3d.5 accounting scoped local acceptance (2026-12-20)

Full Python discovery 140/140, exit 0, 5.626s. Injected memfd allocation/write/seal, pre-close failure and lease transfer failure; concurrent snapshot 8 workers x40; cross-generation quarantine capacity fixture. Actual three sandbox fault snapshots show 126999123 charged bytes reserved/active, cleanup quarantine retains full charge, all three release to zero; five process fixtures pass. Evidence /tmp/tunnel-l62d3d5-fault.ibc49BXa; previous four pinned probes and 29 verified hashes /tmp/tunnel-l62d3d5-accounting.tZmwS67z. Close injection occurs before actual syscall; constructor combined close failure and ambiguous kernel close outcome not covered, independent Budget instances and RSS/kernel overhead not covered. Scoped candidate remains OPEN for combined constructor rollback/close failure and ownership review; production NO-GO.

### L6.2d.3d.5 combined recovery candidate (2026-12-20)

Constructor rollback retains pre-syscall close failure in Budget cleanup registry; explicit reap retries retained ownership, original error preserved. Linux consumed descriptor EINTR fixture verifies no retry and replacement descriptor survives. Full discovery 142/142, actual five process fixtures and three accounting snapshots released to zero. Evidence /tmp/tunnel-l62d3d5-combined.KqlWJ0fA. Close error distinction currently uses errno-less injected failure vs Linux syscall error; requires explicit fault type and owner close/reap transition review, automatic registry reaping integration and EBADF/other error policy before scoped closure. No production acceptance.

### L6.2d.3d.5 cleanup integration candidate (2026-12-20)

Explicit CloseNotAttempted, Linux consumed descriptor policy, Manager registered budget reap, owner close state reconciliation and cross-generation close/EBADF fixture implemented. Full Python discovery 143/143 exit 0; five actual process fixtures pass and three sandbox accounting snapshots zero. Evidence /tmp/tunnel-l62d3d5-integration.a6q1vTKm. Manager accepts explicit budget before construction, but ExecutorManager authority factory does not yet own/register the budget before first store construction; independent budget admission and shutdown registry integration remain open. Scoped closure deferred, production NO-GO.

### L6.2d.3d.5 authority budget candidate (2026-12-20)

Authority factory creates 480 MiB budget before construction, build_store uses it, install rejects foreign budget, shutdown fences new work and reaps registered cleanup. First constructor failure, foreign admission and overlapping generations fixture; full discovery 144/144, four actual historical probes, five process fixtures and three zero accounting snapshots pass. Evidence /tmp/tunnel-l62d3d5-authority.jm5qUBkd. Remaining ownership gap: successfully built but never installed stores are caller-owned and not tracked by shutdown; multiple independent authority factories each own a budget. Actual fault fixture still uses subset/private setup. Scoped closure deferred until explicit uninstalled-store contract and factory scope review. Production NO-GO.

### L6.2d.3d.5 accounting scoped local CLOSED (2026-12-20)

Process-wide shared 480 MiB authority budget, uninstalled registry, registered-only install ownership transfer and shutdown reclamation verified. Final Python discovery 144/144 exit 0 (5.575s), four historical manifest probes, 67 successful trace opens zero violations, five actual process fixtures. Three full historical authority factory sandbox fault snapshots charge 402808581 bytes each; cleanup quarantine retains full charge; all release to zero. Evidence /tmp/tunnel-l62d3d5-final.zsxIV7BP. Scope cooperative callers in one Python process, not cross-process host cap, RSS/kernel overhead, hostile caller or externally signed authority; Node mismatch diagnostic only. Fault barrier and pre-syscall close failure injection are test-only. Production NO-GO. Next L6.2d.3d.6 integrated storage. No commit/push/restart.

### L6.2d.3d.6 integrated storage initial candidate (2026-12-20)

New integrated_storage_fixture.py executes full historical authority construction, fstat/seals, actual FUSE Go/Node hashes and modes, capacity rejection during live mount, four fixed executor probes, release and full replacement, stale token rejection, new Node execution and final zero accounting. Full Python discovery 144/144; evidence /tmp/tunnel-l62d3d6-integrated.O3i8MIa6. Sequential replacement after old release, not simultaneous full generations (capacity prohibits); combined active fault/replacement and integrated shutdown acceptance pending. Fixture reuses historical check.py setup; no real dependency/build acceptance, production NO-GO. Stage OPEN.

### L6.2d.3d.6 integrated fault recovery candidate (2026-12-20)

Full historical authority cancellation, daemon crash and injected cleanup failure each reject second full construction while original reservation remains, release old generation, rebuild, reject stale token, execute replacement Node and shutdown to zero. Actual leader/remaining descendant process fixtures also pass, but use synthetic store and are not yet combined with full authority accounting. Full Python discovery 144/144; evidence /tmp/tunnel-l62d3d6-recovery.wHhv0W6o. Shutdown exercised after recovery, not while pending; pending shutdown and full authority remaining-descendant combination remain open. Stage OPEN, production NO-GO.

### L6.2d.3d.6 integrated storage scoped local CLOSED (2026-12-20)

Full historical authority storage, actual FUSE mount and real cooperative leader/remaining descendant process group fixture; explicit filesystem release barrier holds descendant through shutdown and repeated reap, admission fenced, 402808581 bytes retained in quarantine until descendant exits, final zero. Full Python discovery 144/144. Evidence /tmp/tunnel-l62d3d6-pending.nyQZkAym; prior integrated normal and fault recovery indexes /tmp/tunnel-l62d3d6-integrated.latest and /tmp/tunnel-l62d3d6-recovery.latest. Descendant fixture invokes host Python through private _invoke under actual FUSE lease, not sealed bwrap descendant; cooperative containment scope only. Actual bwrap cancellation/crash/injected cleanup verified in prior integrated recovery. No hostile descendant, kernel hang, real dependency installation/build or hosted acceptance. Production NO-GO. Next L6.2d.4 dependency isolation.

### L6.2d.4 dependency isolation initial candidate (2026-12-20)

Actual full historical authority FUSE, bwrap and seccomp via test-only private command substitution: sealed package.json write EROFS, host /home/louis absent, numeric TEST-NET connection ENETUNREACH; Go missing module GOPROXY=off fails with explicit offline env; PNPM offline fetch fails at read-only lockfile write, not missing cache proof. Full Python discovery results in /tmp/tunnel-l62d4-first.qP13KduL. Existing Go selected dependency provenance verifies extracted tree, ZIP and go.mod h1; existing PNPM provenance covers distribution not full dependency store. Next writable isolated project staging with pinned lockfile, positive/negative offline cache and tamper fixtures, production command admission and independent cache provenance. Stage OPEN, production NO-GO. No real install/build acceptance.

### L6.2d.4 staging boundary candidate (2026-12-20)

Actual per-path diagnosis: source and deps EROFS, private root writable (not host escape). Test-only command adds --remount-ro /; all three denied, workspace writable, host home absent. Four input hashes verified after offline commands. Nonempty Go cache fixture copies github.com/google/uuid v1.6.0, verifies extracted tree, ZIP and go.mod against current go.sum, actual sealed Go mod download succeeds offline; missing module rejected. PNPM frozen offline install only empty dependency graph, nonempty store and missing package acceptance pending. Full Python discovery 145/145. Evidence /tmp/tunnel-l62d4-boundary.UxP7GUlh. Host staging pins derived from fixture inputs, not independent release authority; mutable host cache copy not sealed. Stage OPEN, production NO-GO.

### L6.2d.4 PNPM offline store candidate (2026-12-20)

Host metadata75MiB and historical v11 store79MiB identified. Native read-only store attempt failed missing offline metadata; sealed Node/PNPM JS launcher with isolated writable store copy and read-only metadata succeeds actual adminui frozen offline ignore-scripts install 126 packages, downloaded0; empty store fails ERR_PNPM_NO_OFFLINE_TARBALL. Both preserve package.json/lockfile hashes. 3781 blobs match historical SHA512 inventory, 126 installed package index bindings match historical lockfile SRI/index hashes, corrupt blob rejected by independent verifier then restored. Evidence /tmp/tunnel-l62d4-pnpm.T8qAPYZQ. Corruption tested by verifier after install, not mandatory pre-admission or actual corrupt install; writable store copy, no sealed dependency cache, host fallback not separately probed in this fixture, native launcher failure unresolved. Full Python145/145. Stage OPEN, production NO-GO.

### L6.2d.4 dependency cache sealing candidate (2026-12-20)

Added pinned inventory admission and real SealedStore/FUSE fixture for Go cache, PNPM content blobs and metadata. Historical 3781 SHA512 blobs verified; current SHA256 manifest captured (not independently pinned release manifest). Logical bytes147569763; shared 480MiB budget rejects simultaneous historical toolchain and dependency cache; after toolchain release cache seals and three actual FUSE views read/hash and reject writes, final budget zero. Unit pin/corruption rejection before allocation, source mutation after sealing and release pass; full Python146/146. Evidence /tmp/tunnel-l62d4-sealing.Z45cXJHO. PNPM SQLite index not included in sealed views, no sealed-to-writable installation copy yet; actual integrated install blocked by capacity, native launcher and dedicated host fallback pending. No production admission, stage OPEN, production NO-GO.

### L6.2d.4 capacity candidate (2026-12-20)

Measured full logical548389867 unique544848646 bytes including SQLite. Full metadata-only offline succeeds; no metadata and platform-only fail. Scoped pnpm-meta-v1 TypeScript 5.7.3 projection preserves selected raw record and policy timestamps; actual sealed toolchain offline install126 downloaded0 and empty store rejected. Combined physical SealedStore six views including SQLite charges499812833 bytes under unchanged480MiB cap, remaining3503647, close zero. Separate install uses writable cache copy, not combined mount; projection not full supply-chain policy equivalence or independent authority, no production admission. Full Python results in /tmp/tunnel-l62d4-capacity.O0zn0NHH. Stage OPEN, production NO-GO.

### L6.2d.4 combined execution candidate (2026-12-20)

Actual six-view combined store under shared480MiB budget, FUSE materializes PNPM blobs and SQLite to writable isolated copy; Go cache and projected metadata directly read-only mounted. Actual Go cached download and missing module, PNPM126 packages downloaded0 and missing tarball, host home absent and root/cache EROFS, post-install manifest hashes, final zero all pass twice. Historical prior evidence combined manifest SHA256 pinned in fixture; wrong pin and corrupted SQLite rejected before reservation. Full Python147/147. Evidence /tmp/tunnel-l62d4-binding.myM4PFEG. Private test command substitution and Manager bypass historical production authority; prior evidence pin not independent signed release authority. Metadata policy success uses cached verification, not fresh policy equivalence. Writable installation copy outside sealed budget; no production admission, native launcher unresolved. Stage OPEN, production NO-GO.

### L6.2d.4 fresh policy candidate (2026-12-20)

Fresh verification excludes lockfile-verified.jsonl and uses --no-trust-lockfile. Full metadata-full, projected metadata and native launcher all fail actual offline verification with ERR_PNPM_NO_OFFLINE_META for platform dependencies; policy equivalence NOT established. Added deterministic projection binding, record bounds and timestamp/integrity/version tampering fixtures; historical TypeScript projection byte equality checked. Separate cooperative workspace reservation and post-write audit prototype, not hard disk quota or integrated lifecycle. Python149/149, evidence /tmp/tunnel-l62d4-policy.BlVzS8mT. 480MiB unchanged. Stage OPEN, production NO-GO.

### L6.2d.4 fresh metadata closure candidate (2026-12-20)

Lockfile173 versions/171 names, historical full cache only17 matching records. Acquired official npm registry HTTPS packuments, projected pinned versions with lockfile SRI/name/version/time checks, recorded source and raw/projected SHA256. Actual no cached verification and --no-trust-lockfile passes173 entries on both Node wrapper and native launcher, installs126 downloaded0. Missing TypeScript metadata actual native rejects. Projection approx2MiB; full unprojected registry baseline not yet retained/run, raw packuments hashes only, no signed independent authority or fresh combined sealed capacity acceptance. Python151 tests, evidence /tmp/tunnel-l62d4-closure.MKqt9ilg. Stage OPEN, production NO-GO, 480MiB unchanged.

### L6.2d.4 fresh combined acceptance candidate (2026-12-20)

Saved171 raw registry packuments and full eligible-version metadata plus projected173 versions; verified raw hashes and projected bytes against lockfile. Native fresh full/projected both pass173 policy entries, install126 downloaded0. Combined six-view actual sealed storage475074376 bytes, available28242104 under480MiB; native fresh173, Go positive/negative, PNPM missing tarball, boundary, corrupt SQLite rejection, release zero pass. Actual tampered metadata SRI prefix sha512->sha513 still passes PNPM fresh policy and install; pinned inventory comparison rejects, so mandatory external integrity admission remains essential. Full151 Python pass. Evidence /tmp/tunnel-l62d4-freshcombined.lXBuy7Ib. Manifest is local acquisition evidence, not signed independent release authority; full comparison excludes versions lacking integrity/time; fixture private executor substitution, workspace hard quota and production admission pending. Stage OPEN, production NO-GO.

### L6.2d.4 dependency authority candidate (2026-12-20)

Previous fresh combined run confirmed exit0, actual475074376 bytes, remaining28242104. Added separate DependencyExecutor factory with fixed historical manifest and project pins, shared480MiB budget, generation admission and fixed native PNPM/Go command construction without monkeypatch. Actual fresh173 policy/126 installs, Go cached, both missing negatives, foreign token rejection and release zero. Direct constructor/wrong manifest unit rejection. Not yet integrated into existing ExecutorManager factory or signed release authority; no hard workspace quota, actual metadata tamper and real cross-generation replacement pending. Python152 tests. Evidence /tmp/tunnel-l62d4-admission.flgWxTGI. Stage OPEN, production NO-GO.

### L6.2d.4 unified authority candidate (2026-12-20)

ExecutorManager.from_authority now admits fixed dependency policy; former DependencyExecutor is alias only. Shared manager, budget, generation and cleanup registry. Actual metadata tampering rejected with charge unchanged, second full store capacity rejected, retire/reinstall rejects stale token and new Go succeeds, native PNPM fresh173/126 downloaded0, final zero. Python152/152. Evidence /tmp/tunnel-l62d4-unified.WygFjiIH. Sequential replacement only; dependency-specific quarantine fault acceptance, hard workspace quota and signed deployment authority remain open. Stage OPEN, production NO-GO.

### L6.2d.4 dependency fault recovery (partial)
Go and native PNPM launch cancellation and injected wait failure passed in the prior fixture; actual executable observation and FUSE daemon crash passed for both with final sealed capacity released. Evidence: /tmp/tunnel-l62d4-active.TqIl1QiN. Procfs observation is not a deterministic dependency-processing barrier. Remaining descendant, shutdown while pending, cross-generation fault recovery and hard workspace accounting remain open; production NO-GO.

### L6.2d.4 — pending containment acceptance (2026-12-20)

Local scoped evidence: /tmp/tunnel-l62d4-next.a5vwu5iz. Native Go and PNPM reached PIDFD SIGSTOP
barriers and daemon-crash release; both fixture exit codes 0. Three
authority-backed combined-store scenarios passed: remaining descendant,
cross-generation recovery, shutdown while pending. Each retained
475074376 bytes under the 503316480-byte shared cap and retained its
workspace until reaping; each released to zero. Capacity rejection and
stale token rejection verified, new generation executed Go successfully.
Python regression 152/152. Descendant injection substitutes a real host
process at the launch boundary, not a native sandbox descendant or escape
proof. PIDFD observation remains timing-dependent before acquisition.
Cross-generation recovery is sequential after release, not concurrent
full-store admission. Workspace hard accounting, independent trust root,
cleanup failure atomicity and integrated build remain open. Production
NO-GO; no commit, push or service restart.

### L6.2d.4 — hard workspace prototype (2026-12-20)

Evidence: /tmp/tunnel-l62d4-workspace.ry29iwVW. Private namespace tmpfs 1 MiB actual ENOSPC;
injected unmount failure retained reservation and mount, retry released
to zero. HardWorkspace integrated into dependency executor; provisional
256 MiB per workspace / 512 MiB shared workspace budget, separate from
480 MiB sealed storage. Python regression 154/154. Full native dependency
integration with new workspace mount not yet verified. Requires private
mount namespace; production namespace admission, inode/metadata accounting,
sandbox /tmp limits, actual busy unmount and cross-generation workspace
recovery remain open. Production NO-GO.

### L6.2d.4 — hard workspace integration (2026-12-20)

Native Go/PNPM, actual EBUSY and inode ENOSPC passed at
/tmp/tunnel-l62d4-workspace-native.SHOJGCZd.
Cross-generation workspace retention and release passed at /tmp/tunnel-l62d4-workspace-cross.U2jZA829.
Final Python regression 156/156. Admission additionally rejects mount
namespace equal to visible PID 1, initial user namespace and shared/slave
propagation; this is a cooperative check, not independent namespace
attestation. Dependency /work, /deps, /tmp share bounded tmpfs; root,
closure, lib and metadata are read-only. Bubblewrap --dev and --proc
remain separate special mounts; their writable surfaces and resource
limits require runtime mount audit and further hardening. Historical
version probe path still uses separate /tmp tmpfs. No claim of complete
writable-space containment. Production NO-GO.

### L6.2d.4 — bounded mount compatibility (2026-12-20)

Evidence: /tmp/tunnel-l62d4-mount-native.XGkverR7. Historical Go/Node/PNPM/Corepack and native Go/PNPM
passed with bounded /tmp and restricted device mounts. Historical
fixture repaired to use manager-owned store instead of foreign budget.
Original failure retained. Actual mountinfo audit in
/tmp/tunnel-l62d4-mount-audit.vQZMRtEJ verified read-only root/proc
and bounded tmpfs. Namespace parent identity environment fallback is
diagnostic only, not independent attestation. Per-invocation mandatory
runtime mount audit, native descendant and deterministic exec barrier
remain open. Production NO-GO.

### L6.2d.4 — native audit gate (2026-12-20)

Evidence: /tmp/tunnel-l62d4-audit-gate.eyWjXrLE. Static AArch64 launcher compiled with warnings as errors.
Actual sandbox valid/extra writable mount/512 MiB capacity/wrong device
tests passed (0/125/125/125). Kernel NS_GET_USERNS ownership check rejects
user-only namespace (EPERM); environment fallback removed. Executor
requires root-owned executable /usr/local/libexec/tunnel-mount-audit
and non-writable non-symlink ancestors. No host installation performed.
Mandatory entry wiring implemented but installed authority and full
end-to-end gate not yet validated. Audit does not yet attest exact
expected mount set, tmpfs filesystem identity, or per-job inode limit;
independent trust root, native descendant and exec barrier remain open.
Final Python regression 157/157. Production NO-GO.

### L6.2d.4 — launcher authority and mount contract (2026-12-20)

Evidence: /tmp/tunnel-l62d4-contract.LXUILwjL. Required read-only mount presence and uniqueness,
tmpfs identity and inode ceiling verified by seven native contract cases.
Host root maps to overflow UID in unprivileged namespace; sudo requires
password. Root ownership not relaxed. Host-side admit/launch helper
checks path ownership and digest, seals memfd and passes FD to child.
Authority accepts launcher_sha256; manager duplicates and closes FD.
Legacy policy cannot execute protected entry without launcher authority.
Native Bubblewrap/seccomp fixture passed with --perms 0555 --ro-bind-data;
direct /proc/self/fd and --ro-bind-fd failed and are not used.
Path replacement test verifies sealed snapshot, not concurrent host
path admission. Manager lifecycle regression passed. Python 162/162.
Host installation and actual manager sealed-toolchain end-to-end
execution with installed authority remain unverified; helper not wired
to production service. Native descendant and deterministic barrier open.
Production NO-GO.

L6.2d.4 diagnostic manager integration: actual Go and PNPM dependency execution passed with authority-pinned sealed launcher FD, workspace and storage budgets returned to zero. Evidence /tmp/tunnel-l62d4-manager.o7aRpRbF. Host installed admission, concurrent path replacement, historical launcher integration, native descendant and deterministic exec barrier remain open. Production NO-GO.

L6.2d.4 historical sealed launcher: Go/Node/PNPM/Corepack 4/4 actual manager execution passed, storage released. Native fork fixture leader exit and descendant output observed, sandbox exited 0; explicit descendant identity/reaping proof still open. Admission race and deterministic exec barrier remain open. Python 162/162. Evidence /tmp/tunnel-l62d4-historical.b3l42PCE. Production NO-GO.

L6.2d.4: isolated root-owned admission path replacement race passed with open-FD barrier; native sandbox fork fixture verified parent/child executable device+inode, session, start time, live pidfds, exit readiness and procfs disappearance after release. Cooperative native readiness barrier is not a deterministic exec interception for real Go/PNPM; that gate remains open. Python 162/162. Evidence /tmp/tunnel-l62d4-race.t6L0y1qP. Production NO-GO.

L6.2d.4 deterministic exec barrier: test-only ptrace tracer with TRACEEXEC/FORK/VFORK/CLONE and EXITKILL intercepted actual sealed Go and PNPM executable paths at kernel exec stops. Cancellation 2/2 passed, pidfd exit and both budgets zero. No production seccomp or Yama change. Fixture validates path identity, not independent executable digest at stop; tracer wrapper changes process topology. Original daemon crash/cleanup faults not repeated under ptrace. Host trusted installation and independent authority remain open. Evidence /tmp/tunnel-l62d4-exec.eHrK1Ewc. Production NO-GO.

L6.2d.4 final local fault acceptance: Go/PNPM deterministic TRACEEXEC daemon crash and injected wait failure 4/4 passed; stopped executable SHA-256 matched source, PIDFD live/starttime checks and exit verified, quarantine retained budgets until recovery. Prior cancellation 2/2 and six normal integrations retained. Local fault acceptance complete; production gate remains NO-GO: host root-owned launcher installation and independently provisioned authority digest not validated, host launch helper not wired into production, tracer topology and injected cleanup failure are diagnostic only. L6.2d.5 integrated build and later gates remain outstanding. Evidence /tmp/tunnel-l62d4-finalfault.lHhUrFHG.

### L6.2d.5a — Build Mount Contract (2026-12-20, local acceptance)
- Independent build audit mode requires read-only /src, /go, /modules, /proc and root; /work and /tmp share bounded tmpfs, with 256 MiB and 65536 inode limits and nodev/nosuid/noexec. Reject duplicate required mounts, unexpected mounts and incorrect or duplicate devices; require all four allowed character devices.
- Actual Bubblewrap/HardWorkspace and private mount/PID namespace chroot fixtures: 23/23 PASS, including same-topology positive control and three independent missing-flag denials. Historical/dependency fixtures 7/7 PASS; Python regression 162/162 PASS (5.638s). Evidence: /tmp/tunnel-l62d5a-accept.3g26SH3f. Prior L6.2d.4 evidence retained.
- Local mount contract accepted only. Integrated isolated_build.py wiring, sealed input admission, trusted launcher, output verification and cancellation/quarantine remain open. Production NO-GO; FUSE54 and Serialized default unchanged.

### L6.2d.5b — Build Input Admission (2026-12-20, local acceptance closed)

Independent manifest and origin pins bind canonical view inventories and exact topology to three sealed input views. Deterministic interleaving between manager borrow and mount-owner borrow rejects replacement and shutdown before FUSE mount; unresolved injected CleanupPending retains the retired generation reservation across replacement, repeated reap, capacity exhaustion and shutdown until recovery. Global exhaustion uses real shared Budget.reserve leases without changing the limit; admission recovers after release. Local admission 16/16, real FUSE three-view replacement/shutdown and lease release PASS, full Python regression 178/178 (6.008s). Evidence: /tmp/tunnel-l62d5b-closure.fKgIdMBY (SHA256SUMS verified); prior evidence retained. Origin receipts are normalized local inventories, not production authority; cleanup failure is injected, not a kernel unmount failure. Production remains NO-GO; FUSE54 gate and Serialized default / Experimental opt-in unchanged. Next: L6.2d.5c Trusted Launcher/HardWorkspace integration, then offline build/output verification, fault recovery and final regression.

### L6.2d.5c — Trusted Launcher / HardWorkspace integration (2026-12-20, local acceptance closed)

The ARM64 fixture ran the static diagnostic executable through the sealed FUSE views, Trusted Launcher, mount audit, seccomp and HardWorkspace. It verified wrong-digest rejection, caller FD closure, capacity rejection and shutdown cleanup. Injected deferred process and mount cleanup retained both budget reservations across generation replacement and repeated reap. The replacement generation still executed successfully. The fixture also checked workspace unmount retry and verified that a mount target collision leaves the existing directory intact. The executor verifies its owned launcher descriptor and releases it even if input shutdown raises.

Full Python regression passed 178/178 in 5.910s. Verified evidence is in `/tmp/tunnel-l62d5c-closure.A0zxBeha`. Earlier evidence remains available. Cleanup faults were injected. The actual offline Go build and output verification are L6.2d.5d. Production remains NO-GO under the FUSE54 gate. Serialized is the default and Experimental is opt-in.

### L6.2d.5d — Offline Go build and output verification (2026-12-20, deferred; NOT PASS)

The Linux ARM64 runtime target reached real Go compilation inside the network-isolated BuildExecutor using sealed source, Go 1.27.5 and locally staged module views. Compilation hit ENOSPC under the 256 MiB HardWorkspace contract and exited 1 without producing a verified runtime binary. BuildExecutor now supports a trusted output verifier while the workspace is live. The real FUSE diagnostic fixture passed both verifier success and rejection cleanup. Full Python regression passed 178/178. Evidence directory: /tmp/tunnel-l62d5d-offline.8dXMLvOe. Completion requires a build strategy that fits the existing workspace limit and passes runtime binary metadata and SHA-256 verification. Production remains NO-GO.

The cache-miss retry also exited 1 with ENOSPC. Evidence: /tmp/tunnel-l62d5d-cache-miss-retry.Brs2eSHu (5/5 SHA-256 verified). Experimental cache helper, injection and serial compilation changes isolated in /tmp/tunnel-l62d5d-deferred.q5k4VGwV (SHA-256 verified). No workspace limit relaxation. L6.2d.5d remains deferred, not closed or PASS. L6.2d.5e may proceed independently with a small diagnostic build fixture. Production NO-GO.

### L6.2d.5e — Small build fault recovery (2026-12-20, scoped local acceptance)

Real sealed three-view FUSE/Bubblewrap static build probe reached an explicit flushed ACTIVE marker before cancellation or daemon SIGKILL. Both faults rejected output verification, reaped the launcher, released workspace reservations and allowed a replacement generation to verify output. Existing injected process/mount cleanup, cross-generation reservation, workspace unmount retry and target ownership fixtures passed again. Full Python regression 178/178, exit 0. Evidence: /tmp/tunnel-l62d5e-fault.p0zVTdmv and /tmp/tunnel-l62d5e-regression.d1UOeTcC (SHA-256 verified). Initial native-stop barrier attempt failed; evidence retained at /tmp/tunnel-l62d5e-fault.Pgu3ozXS. This is a static diagnostic build, not full offline runtime build acceptance. L6.2d.5d remains deferred; Production NO-GO, FUSE54 unchanged.

### L6.2d — Integrated Build final scoped regression (2026-12-20, OPEN)

Fresh Linux ARM64 private-namespace regression: build mount audit, sealed input FUSE, HardWorkspace, integrated executor and active build fault fixtures all exited 0; Python 178/178 in 5.640s, exit 0. Seven evidence files verified by SHA-256 in /tmp/tunnel-l62d-final.g943ilJ3. Review: independent manifest/origin pins and generation admission; shared /tmp and /work hard quota, read-only inputs/root/proc, restricted devices, trusted launcher descriptor and scoped AArch64 seccomp; pending cleanup retains reservations and replacement generation recovery is tested. Limits: cleanup failures are injected, host writers outside boundary, verifier is trusted and runs before final cleanup (must not publish externally before execute returns), close serializes behind active execution rather than independently cancelling it; scoped diagnostic is not full runtime compilation or production security certification. No new skips or capacity/timeout relaxation. L6.2d.5d DEFERRED, ENOSPC unresolved; L6.2d remains OPEN, Production NO-GO, FUSE54 unchanged, Serialized default and Experimental opt-in.

### L6.2d — Build transaction and shutdown refinement (2026-12-20, scoped acceptance)

BuildExecutor now signals shutdown before waiting for its serialization lock, combines caller cancellation with shutdown, rejects new admission and checks cancellation before verification and after cleanup. Verification prepares a detached trusted result; return occurs after mount/workspace/borrow cleanup. External publication remains caller responsibility; arbitrary verifier side effects cannot be rolled back and a blocking trusted verifier is not forcibly interrupted. Real static build fixture demonstrated prepared result withheld on injected workspace unmount failure, retained reservation and recovery, active shutdown cancellation via flushed ACTIVE barrier, launcher reaping and post-close rejection. Existing integrated and active fault fixtures passed; Python 178/178 in 5.627s. Eight evidence files SHA-256 verified at /tmp/tunnel-l62d-transaction.P9p6gJAe. L6.2d.5d remains DEFERRED; L6.2d OPEN, Production NO-GO, FUSE54 unchanged.

### L6.2d — Shutdown boundary fixtures (2026-12-20, scoped acceptance)

Four additional deterministic cases passed: shutdown during trusted verification (event barrier, prepared result rejected), concurrent admission after shutdown signal (rejected before serialization lock), shutdown with injected workspace unmount failure (reservation and pending entry retained across repeated close), and repeated shutdown after successful recovery (no double release). Existing transaction, integrated build and real active fault fixtures passed; Python 178/178 in 5.694s. Evidence /tmp/tunnel-l62d-boundary.tTOtXOhB, eight SHA-256 entries verified. No executor implementation change required by these cases. Result commit linearization is the final cancellation check; a later shutdown cannot revoke an already committed result. Trusted verifier must cooperate/return; external side effects are not transactional. L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO, FUSE54 unchanged.

### L6.2d — Final review inventory (2026-12-21, OPEN)

Historical evidence integrity: all 15 available L6.2d SHA256SUMS manifests, 87 entries verified. Earlier failed native-stop fixture had no original manifest; copied its log and exit code into the new review evidence, without retroactively claiming original integrity. Review snapshot /tmp/tunnel-l62d-review.JKiGApXz includes tracked diff, 122 untracked file hashes (17 generated pyc files excluded from future commit candidates), Python AST parsing and source whitespace checks. Tracked diff check passed. This is inventory/static review plus prior focused contract reviews, not a fresh line-by-line audit of all accumulated Go and Python changes.

Acceptance matrix: L6.2d.5a mount contract, .5b input admission/origin/generation/capacity, .5c trusted launcher and hard workspace, .5e diagnostic fault recovery, transaction and shutdown boundaries PASS in scoped Linux ARM64 fixtures. .5d actual offline runtime build DEFERRED (ENOSPC, no verified runtime binary). Latest Python 178/178; historical hashes establish evidence integrity, not new execution. Trusted verifier side effects/cooperation, injected cleanup faults, host writer boundary and scoped seccomp remain limitations. FUSE54 and other production gates unchanged; Serialized default, Experimental opt-in.

Next roadmap: L6.2e final build provenance acceptance remains gated by unresolved .5d; L6.3 effective config provenance may be proposed independently, then L6.4 artifact binding, L6.5 negative verification and L7 isolated rollback rehearsal. No implied authorization to start or close any stage. L6.2d OPEN, Production NO-GO.

### L6.3a — Effective config provenance initial scoped acceptance (2026-12-21)

Added allowlisted schema-1 EffectiveConfigRecord to runtime startup metadata, canonical JSON and SHA-256; tracks STDIO mode, configured concurrency and initialized-notification policy and their winning sources via existing file/environment lookup and CLI changed flags. Regular YAML is environment-first; explicit profiles override ambient environment; CLI wins; empty effective environment values retain default behavior. Three flavors, default/YAML/env/CLI mode matrix, profile lookup precedence, empty mode, concurrency CLI override, initialization environment, secret omission, stable/changed digest and invalid/implicit multiplexed record fixtures pass. Initial compile error corrected. Runtimeconfig full package passed; runtimecli/runtimeapp compiled (no tests). Evidence /tmp/tunnel-l63a.2SyxqWQi. Record is scoped startup policy, not full config or attestation; profile end-to-end matrix, runtime consumer binding, broader repository regression and complete negative matrix remain pending. L6.3 OPEN; L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO.

### L6.3b — Effective config authority (2026-12-21, scoped local acceptance)

Loader-owned private digest binds canonical schema-1 policy record to the selected flavor and winning source labels; VerifyEffectiveConfig rejects noncanonical bytes (including duplicates) and a digest mismatch. Full and runtime Fx assembly validate the copied MCP policy values against the loader-owned pin; runtime-cloudflared also validates its own flavor. Legacy zero-record programmatic configs remain supported without an authority claim. This is a cooperative in-process boundary, not cryptographic attestation against code with full process access or custom Fx overrides. Caller must not concurrently mutate config during copy; trusted programmatic callers can construct unprovenanced configs. The observer is detached from the returned effective lookup after record preparation, avoiding retained mutable source state. Effective config remains limited to mode, configured concurrency and initialization notification, not credentials, bindings or complete runtime state. Flavor-specific pins intentionally differ; shared config parity fixtures validate each authority and compare the normalized policy and all other shared metadata.

Three flavors x named/file profile matrix, profile overrides ambient and CLI overrides profile, exact canonical validation, source forgery, digest mismatch, record removal, consumer drift and full/runtime/cloudflared Fx negative cases passed. Targeted package regression exit 0. Evidence /tmp/tunnel-l63b.L7edkdAo (SHA256SUMS). Race x3 completed exit 0 (RACE-SHA256SUMS verified); complete Go repository regression completed under execution efee47ab-4939-4b1d-8c95-362f93762b25, overall exit 0, 61 passing packages and 8 packages with no test files, zero failing packages; E2E package passed in 52.146s. REGRESSION-SHA256SUMS 4/4 verified, specialist evidence 12/12 verified, race evidence 2/2 verified (race entries overlap). Eight archived source snapshots matched the current files; tracked diff check passed. No new skips or timeout changes. Full repository race was not run in this round. The config authority only binds the three allowlisted MCP policy fields and flavor/source labels; unprovenanced programmatic configs and trusted Fx overrides remain outside this guarantee. L6.3b scoped local acceptance complete; further external provenance/publication binding remains L6.3/L6.4. L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged.

### L6.3c — Effective config evidence export (2026-12-21, scoped local acceptance)

All three client flavors support explicit `run --effective-config` with the normal run configuration flags and source precedence. The existing loader runs once; export returns before Fx construction, listeners, child process or cloudflared startup. Full-client enabled embedded stubs are rejected because a process-owned endpoint cannot be represented by a no-start diagnostic. No new root command or environment setting. Output is one JSON line containing `record` (canonical schema-1 allowlisted JSON) and `sha256` (loader-owned digest of exactly the record bytes). Export checks loader pin, actual MCP policy fields and exact flavor; legacy unprovenanced configs, forged labels, changed consumer values and digest mismatch fail without emitting JSON. The digest in the envelope is integrity evidence, not an external signature or independent trust anchor. No raw config, credentials, target identifiers, paths or command arguments included. Loader/authority/writer errors in export mode are generic, while ordinary CLI parse errors before dispatch remain existing behavior; a failing writer may leave partial bytes and consumers must require successful exit plus exact verification. Full configuration validation is still required; not a live-process measurement.

Specialist execution 85b9c4c6-f549-4e74-869f-ade9a138d833 exit 0, five passing packages (runtimeconfig, runtimecli, full/runtime/runtime-cloudflared command tests). Fixtures verify stable output, digest recomputation, redaction, no launch with nonexistent command, invalid config zero output, flavor mismatch, missing authority, source and consumer tampering, short/error writer and full embedded stub rejection. Flag surface tests updated only for the explicit diagnostic flag. Evidence /tmp/tunnel-l63c.sUdw8Ybi (SHA256SUMS verified); Race detector x3 passed all five specialist packages (race-exit 0); complete Go repository regression finished under execution 0282d7c7-4ed9-42b1-9532-51effcfb4a9c, getExecution completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; E2E passed in 54.056s. REGRESSION-SHA256SUMS 4/4 and specialist SHA256SUMS 13/13 verified (manifest SHA-256 respectively 644beb127921922d819b899231b646e6403b6d01223b973b1f0f1a2a4f785a19 and 227ed917ec7d8dda9201941542e4b8ce799a2bd3b43b988e7896a4c3af55b1e3). All 11 live source files matched their recorded snapshots; scoped Git diff review (including new untracked evidence export files) and git diff --check found no blocking issue. No failed tests requiring correction, duplicate regression launch, timeout increase or new skips. Full repository race was not run in this round. L6.3c scoped local acceptance complete; external provenance/publication binding and live-state attestation are outside this scope. L6.3 OPEN; L6.2d.5d DEFERRED; L6.2d OPEN; Production NO-GO; FUSE54 unchanged.

### L6.3d — Effective config evidence binding (2026-12-21, scoped local acceptance)

The existing roadmap reserves complete runtime artifact provenance (source/build/config, archive checksums and SBOM) for L6.4. This independent L6.3d adds an opt-in Go trusted-collector and external-verifier API in pkg/runtimeconfig, without changing the three CLI surfaces, live service startup, config precedence, or existing build/release tooling. A canonical schema-1 signed record binds the loader-authoritative redacted config bytes and SHA-256, exact flavor, externally pinned build_provenance.py schema-1 record SHA-256 (matching source digest shape and target/flavor), actual nonempty streamed binary SHA-256, and fresh 256-bit verifier challenge. Domain-separated Ed25519 signatures cover those canonical bytes; verifier obtains public key, all three expected digests, flavor and challenge independently, rejects noncanonical binding bytes, mismatches, wrong signer, modified artifact/build bytes and malformed input. The one-shot verifier serializes successful acceptance; invalid attempts do not consume it; duplicate and concurrent replay for one instance fail, old signatures fail for a fresh challenge. No production key provisioning, signer service, CLI signing flags or deployment changes. The signing API is a trusted collector boundary, not an arbitrary signing service; externally authenticated/fully verified build record and immutable binary snapshot must be supplied by the caller. It does not itself establish the source/build record origin, authenticate artifact execution, or protect a mutable pathname after verification. Fresh challenges must be tracked by the external caller across verifier instances/restarts; no persistent replay store, certificate/key distribution or release attestation. Signature and digests are not substitutes for L6.4. No raw configuration or build paths are included in signed evidence.

Specialist deterministic fixture execution exit 0: 52 passing test/subtest entries across three flavors, fixed test-only keys and challenges, wrong independent pins, source forgery/consumer drift/missing authority, canonical envelope negatives, replacement signer/bytes, challenge rebinding, old/same/concurrent replay, reader failure, wrong target and missing trust inputs. Evidence /tmp/tunnel-l63d.6cMH9IVV, SHA256SUMS 4/4 checked. Actual locally built three-flavor binary/CLI export and binding smoke with synthetic independently pinned build records and test-only signer completed under 75aab6ba-f68e-437a-8032-8106a717df48, getExecution exit 0, E2E 18.444s (full/runtime/runtime-cloudflared all PASS), ARTIFACT-SHA256SUMS 3/3 verified. This is actual local binary byte verification, not a sealed offline build or authenticated origin receipt. Race x3 passed all five specialist packages, race-exit 0; complete Go repository regression completed under 71241b50-eec1-4279-bf01-aed004215468, getExecution completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; complete E2E 41.072s. REGRESSION-SHA256SUMS 4/4, specialist SHA256SUMS 4/4 and ARTIFACT-SHA256SUMS 3/3 verified; manifest SHA-256 respectively c9501bf826155762ce20ed53a4a567bc22e15e09f7e951cce11da6345180dc07, bdfb18f71c2ea54070b91f53a52e9b5e11f835df41a77f3cd051214386eacaed and 54e3d2beb6bee30393402f1d2ac5b7bc6819afee92208b6b57c847ef5788bb15. All three live source files match archived snapshots. Scoped tracked/untracked diff and security contract review found no blocking issue; git diff --check and formatting checks passed. No actual failed test required repair, no duplicate launch, timeout increase or new skip. Race testing was scoped to five packages, not the full repository. L6.3d scoped local API and fixture acceptance complete. Full build-record semantic/authenticity verification remains a caller prerequisite, not a new resolver; acceptance of an independently pinned build record does not authenticate its origin. Replay prevention is per verifier instance with externally fresh challenges; no persisted global replay guarantee. No L6.4, L6.3 or production closure; L6.2d.5d DEFERRED; L6.2d OPEN; Production NO-GO; FUSE54 unchanged; Serialized default and Experimental opt-in unchanged.

### L6.3e — Effective config final integrated acceptance (2026-12-21, scoped regression accepted; L6.3 OPEN)

Integrated real loader and named/file profile resolution, full adapter and all three real Fx consumer assemblies (populated MCP config, no app.Start), canonical diagnostic writer, loader pin validation, signed binding and external verifier. Independent expected policy fields and source labels are asserted before export; the verified record and exact config bytes match the signed binding. Three flavors x two effective profile policies x two synthetic artifact/build variants x two deterministic challenge values = 24 valid scenarios. All 552 off-diagonal signed-response/build/binary substitutions rejected against independently pinned expectation; invalid attempts do not consume acceptance, all 24 matching responses accepted, all 24 same-instance replays rejected; 24 consumer-drift and 24 source-forgery signing attempts rejected. Challenges are deliberately reused only across fixture rows to isolate single-axis mismatches, not a production practice. A differently named profile with identical effective values/source labels has the same canonical digest by design; profile name/path/credential identity is outside the allowlist. No production implementation or precedence change in this round.

Real locally built full/runtime/runtime-cloudflared executable matrix uses six profile CLI exports (named experimental / file serialized), compares exact bytes to loader record, hashes actual binary streams and verifies signed fixture binding. Six matching responses passed, 30 cross-context genuine signed responses rejected, 24 genuine-signature wrong-flavor binary substitutions rejected. Build records and signer remain synthetic independently pinned test fixtures, not authenticated build origin or an executable-process attestation. Prior standalone source/runtime authority, canonical export, malformed signature, concurrent replay and E2E coverage retained.

Acceptance matrix: L6.3a defaults/YAML/environment/CLI and empty-value policy PASS (retained specialist coverage); L6.3b named/file profile precedence, actual Fx consumer copy and authority PASS; L6.3c exact canonical export, redaction, no-start diagnostic and writer/authority negatives PASS; L6.3d independent config/build/binary pins, signature, challenge and replay protections PASS; L6.3e 24-context combinatorial exchange and six real executable/profile scenarios PASS. Historical L6.3a-d evidence: 9 SHA256SUMS-family manifests, 57/57 listed entries verified (overlapping entries counted per manifest), all existing evidence retained; original source snapshots are historical, not assumed identical to later revisions. Evidence /tmp/tunnel-l63e.bPwHOytf, history.log/history-exit and SHA256SUMS 8/8 checked. Specialist execution f27d0b01-b7b3-484a-9a0b-5755d3bdf8a5 completed exit 0, seven packages passed including actual E2E 7.409s. Race x3 of seven packages (app, config, runtimeconfig, runtimecli and three command packages) passed, race-exit 0. Complete Go regression completed under f5928364-c1bf-406b-bbf7-0bffc10eac24, getExecution status completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; complete E2E 42.247s. REGRESSION-SHA256SUMS 4/4 and specialist SHA256SUMS 8/8 reverified (manifest SHA-256 respectively b3e4a78283f8f8e7c47c473152aa776594d48f90d717fab6ae95d3a364b07a90 and 8d080f48593ab0c0c443bced7bcf1504a57bf680e2eecf1b66fb319062eb21a6). All historical manifests reverified again (57/57 entries, history-final.log protected by HISTORY-FINAL-SHA256SUMS 1/1); both current test sources match archived snapshots. Scoped tracked/untracked diff, formatting and git diff --check passed; no actual failed test required repair, duplicate launch, timeout increase or new skip. Full repository race was not run in this round. L6.3e scoped integrated regression evidence accepted, overall L6.3 remains OPEN pending explicit stage decision and outstanding trust boundaries. No authenticated source/build receipt, production signing/key lifecycle, persistent replay store, live attestation, archive/SBOM or release binding acceptance. No early L6.3 closure; L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO, FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

Final acceptance matrix (local scoped, not production):
- L6.3a effective source resolution, serialized default, explicit experimental opt-in: PASS.
- L6.3b three-flavor named/file profile and CLI override, runtime consumer authority, digest/source negative fixtures: PASS.
- L6.3c exact canonical redacted diagnostic record, no runtime start, writer and authority failure: PASS.
- L6.3d pinned config/build/artifact digest, trusted Ed25519 signature, replacement and challenge replay rejection: PASS.
- L6.3e real loader/Fx consumer/writer/signer/verifier chain, 24/24 valid fixture exchanges, 552/552 cross-context rejects, 24/24 replay rejects, 48/48 drift/forgery rejects; real executable/profile 6/6 valid, 30/30 signed swap rejects, 24/24 wrong binary rejects: PASS.
- Seven-package specialist and race x3, complete Go regression, current and historical evidence verification: PASS.
- Outstanding boundary: profile identity and secrets/full config excluded from redacted digest; equivalent policy/source labels intentionally share digest. Trusted caller must authenticate build record and immutable binary input independently; no production key lifecycle, persistent cross-process replay state, active-process attestation or release/archive/SBOM binding. Existing parser error behavior before diagnostic dispatch, partial writer output and trusted Fx override/unprovenanced programmatic config boundaries remain. Full repo race, sealed offline build/ENOSPC, production deployment and L7 rollback are not accepted by this matrix. L6.4 artifact provenance and L6.5 broader negative verification remain open; do not start publication or equate scoped tests with production approval.

### L6.4a — Runtime artifact identity (2026-12-21, scoped regression accepted; OPEN)

New pkg/artifactprovenance verifier reconstructs canonical schema-1 identity from complete bounded binary snapshot, SHA-256, byte size, exact target/flavor, independently verified source/build record pins, source HEAD/dirty state, effective-config digest and selected Go build metadata (static debug/buildinfo, not execution). Source/build records remain the canonical Python provenance pipeline's responsibility; no second source or config resolver. Check schema/source link, offline-go-v1 environment policy, flags, toolchain and lock digest shapes, selected actual Go version/module/target/OS/arch/CGO/compiler/build mode/trimpath/architecture level, reject VCS metadata, duplicate build settings and race/sanitizer flags. Same immutable bytes feed hash, metadata and existing L6.3d signature/challenge verifier. Artifact snapshot bounded to 256 MiB, source manifest 32 MiB, build record 1 MiB and signed/record envelope 16 KiB; caller must provide immutable byte slices and independently trusted pins/key, no mutable-path or live execution claim. Capture returns canonical bytes only after verification; Verify independently pins record digest and compares exact reconstruction. One-shot signature acceptance reused from L6.3d, externally fresh challenge across instances. Identity deliberately excludes signature/challenge so a fresh challenge for identical bytes and policy remains stable; distinct binary bytes or source/build/config pins distinguish identities, a byte-identical reproducible rebuild is not a distinct artifact. No source/build authenticity, full build closure, actual linker command proof, archive/SBOM or publication authority implied. Source/build semantic/canonical verification remains mandatory caller prerequisite. Record contains no raw secrets or command args.

Metadata-policy deterministic unit matrix and existing six Python Build Provenance tests passed. Local integration driver scripts/runtime_artifact_identity_fixture.py reuses source_provenance.capture/verify_manifest, build_provenance.identity/verify_record/verify_binary_metadata/verify_version_output and offline-go-v1 environment for three local host builds plus same-command runtime rebuild, then scripts/runtimeartifactfixture exercises actual binary bytes, diagnostic output, signed config evidence, cross-flavor repinned binary rejection, canonical record and replay negatives, byte-variant identity and actual rebuild identity. Fixture key and pins local, not release attestation; not sealed offline build, no production modifications. Evidence /tmp/tunnel-l64a.kTdgiyIi: 128 Go unit test/subtest PASS entries, six existing Python build provenance tests PASS. Actual Linux ARM64 fixture execution 0e7bc021-0ac2-46cb-b744-22066a4d8166 completed exit 0 with 57 PASS rows: three actual flavor builds and same-command runtime rebuild using existing verified canonical source/build records, static Go metadata and native version checks, actual CLI diagnostic equality, 6 actual cross-flavor byte replacements and 6 repinned/re-signed wrong-target metadata rejections, record/pin/replay/source/build/byte-variant negatives. Identical runtime rebuild bytes and identity verified; variant with distinct bytes (synthetic appended byte, not a real alternate build) differs and old record rejected. Source inventory verified unchanged before/after local builds and verification; final documentation changes occur after that snapshot. SHA256SUMS 41/41 verified including all binary files, metadata, version output, exact source/build/record/signed config/diagnostic bytes, commands, logs/exits and four new source snapshots; manifest SHA-256 7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38. Race x3 of artifactprovenance/runtimeconfig/runtimecli passed, race-exit 0; complete Go repository regression completed under edc3371d-9fc7-4939-bbbc-fc193412c2f7, getExecution completed exit 0, full-exit 0, 63 passing packages, 8 packages with no test files, zero failing packages; complete E2E 40.126s. REGRESSION-SHA256SUMS 4/4 and original SHA256SUMS 41/41 reverified (regression manifest SHA-256 ea85b57b602deaa4c63540552165516cc8012aca50e4025a5857bc19cf47edcb). All four live implementation/fixture sources match archived snapshots; scoped tracked/untracked diff, gofmt and git diff --check passed. No actual failed test required repair, duplicate launch, increased timeout or new skip. Full repository race not run. Independently rechecked all three exact canonical record bytes, source HEAD/dirty flag, source/build/binary/config SHA-256 links and signed/diagnostic config equality; actual runtime and runtime-rebuild binary and canonical record bytes identical. Artifact record SHA-256: full a5340016dd1f25d2a7d1a6dd0dd330f5a969b609687074bdc782e7227eb35c0e; runtime (and identical rebuild) 201edea9536e7c94cfe9c182861f976c1013b4e1ee93b4666882b1b6b4365f3c; runtime-cloudflared 09740bf4d273d1254eab1fb889c08a21d270f24c6d735574fb2b291884591b61. All records explicitly source_dirty=true; no release-source claim. Scoped local artifact verification and regression matrix PASS. Keep L6.4a OPEN as requested; not closure of L6.4 or permission to publish. Future archive identity/checksum, archive contents and embedded/downloadable SBOM binding remain L6.4; L6.5 broader negative verification and L7 rollback remain outstanding. L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4b — Archive identity and contents verification (2026-12-21, scoped regression accepted; OPEN)

Opt-in scripts/archive_provenance.py layers archive identity onto existing release packaging/verification without changing production scripts, release workflow, or L6.4a record. Independent pins bind exact immutable ZIP bytes, exact verified L6.4a canonical artifact record, and separately approved canonical pre-package inventory (root names, sizes, modes, SHA-256 including external SPDX sidecar). Reconstruct sorted schema-1 archive record with archive SHA-256/size/name/flavor, artifact-record SHA-256, approved inventory SHA-256, binary name/digest and observed member rows; compare exact canonical bytes plus separately pinned manifest digest. Binary name, platform extension, release sidecar stem, required full/runtime/cloudflared membership match existing release allowlist; expected binary digest/size/executable mode must match verified artifact. Verify each member by streaming decompressed bytes and CRC via zipfile without extraction, reject missing/unexpected, duplicate/case alias, unsafe/NUL/Windows/nested paths, symlink/directory/special/non-explicit regular modes, unsupported encoding, size/mode/digest replacement, corrupt local header and malformed ZIP. Existing 1 GiB archive/total uncompressed, 512 MiB member, 64 MiB SBOM bounds retained; immutable byte snapshot is supplied by caller, no claim of general ZIP parser hardening, extraction safety of arbitrary third-party tools, total process RSS bound, or adversarial staging path immutability. ZIP encoding is not required to be canonical; differently encoded archives with same approved member bytes remain distinguishable by exact archive hash. Artifact record and inventory canonical/semantic authenticity and pin provenance are caller prerequisites, not signatures. Existing release verifier remains separate mandatory acceptance; this verifier binds sidecar bytes but does not establish SPDX completeness, license correctness or authentic companion/SBOM identity (L6.4c).

Unit fixture 3 methods PASS including 9 flavor/platform cases, 42 repinned ZIP mutation cases (14 per flavor), independent pin/record encoding/authority/local-header negatives. Actual legacy packager and release verifier used with the three previously verified L6.4a Linux ARM64 binaries and test-only SPDX/companion payload; full/runtime/runtime-cloudflared canonical identities, same-payload repack distinction, old-manifest rejection and actual wrong-flavor binary replacement all PASS (20 PASS log rows including historical pin and final suite). Initial fixture attempt failed due mutating original ZipInfo compression before reading (CRC failure), fixed by reading first and copying metadata; failed attempt retained /tmp/tunnel-l64b.gm04WxqI (initial SHA256SUMS 20/20 verified). Successful execution 69dfd605-dbef-4f0c-9a1a-a4c0dc74d6e1 completed exit 0, evidence /tmp/tunnel-l64b.e3UsxmYI; SHA256SUMS 54/54 verified including actual ZIPs, repacks, staged inputs, manifests, logs and 3 source snapshots; manifest sha256 4a4807287fafe12c11da15d41c8f6ab44f6a97bf48656f65cacecade6d10be1f. L6.4a historical manifest pinned and 41/41 entries verified. Existing release_archive_sbom_test.sh exit 0. Unfiltered Python discovery on pyenv 3.11 failed importing standalone image_contract_smoke_test.py (no zstandard); system 3.10 has zstandard but lacks existing hashlib.file_digest (29 errors); both failed logs/manifests retained. Image CLI is not a unittest module and requires image tarball; import verified on system Python, no image smoke execution claimed. Explicit complete unittest module list on pyenv 3.11 (all actual tests, no test removed/skipped) 181/181 PASS, exit 0, 6.120s. Sequential full Go regression completed under 531aadb0-6428-44c2-85c2-e40b601ac97b, getExecution completed exit 0, go-acceptance-exit 0, 63 passing packages, 8 packages with no test files, zero failing packages; complete E2E 42.806s. REGRESSION-ACCEPTANCE-SHA256SUMS 8/8 verified (manifest SHA-256 3191e96e523a9cc89c6776e1aeca00c7defbb1c183aef96c2ac82c13b5c95396); both failed-discovery manifests (REGRESSION-SHA256SUMS 4/4 and REGRESSION-FINAL-SHA256SUMS 4/4), initial failed fixture manifest 20/20 and successful fixture manifest 54/54 reverified, original failed exit codes retained. Three current source files match recorded snapshots; scoped tracked/untracked diff and git diff --check passed. No actual regression failure remains within unittest/Go scope; standalone image CLI image-smoke not executed. No duplicate regression launch. Final independent reconstruction uses previously pinned L6.4a and L6.4b manifests, exact original/repack records and approved inventory pins: 3/3 original ZIP and 3/3 repack identities verified, 3/3 old manifest rejection; final-identity-review.log linked by FINAL-IDENTITY-SHA256SUMS 1/1 verified. Canonical archive manifest SHA-256 full 42d08bffe2808e94fd69913f1893529c9c7cb2d8b57827ccea28992350ff91c6, runtime a687275cbc94018a10775d632ab8fbc07686475352c202060f6a317d6ae2c780, runtime-cloudflared 35316617b976e77ca02782fc3e90198a37f84adb86f7370a05e3f219086981e1. Scoped local archive verification and regression matrix PASS; L6.4b remains OPEN as requested. SBOM semantic and authentic companion/license provenance remain outside this acceptance. No release publication, no installing dependencies, no timeout/skip change. L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4c — SBOM identity and provenance binding (2026-12-21, scoped final regression accepted; OPEN)

New opt-in scripts/sbom_provenance.py reuses L6.4b exact canonical archive verification against independently pinned L6.4a artifact record, approved inventory and actual immutable ZIP. Independently pin downloadable SPDX name and raw SHA-256; compare exact embedded bytes and digest; parse SPDX 2.3 release-leaf file inventory with duplicate JSON-key rejection, strict canonical root names, exact payload coverage excluding the embedded SBOM itself, unique file names and SPDX IDs, exact documentDescribes file-ID coverage, exactly one SHA256 and optional unique SHA1 (actual member bytes rechecked; SHA1 only compatibility, not trust anchor). No extraction. Canonical schema-1 SBOM identity binds archive/manifest/artifact/inventory and raw sidecar digests, actual binary digest, sorted verified file checksums/IDs, LICENSE/NOTICE/platform license-report digest and independent license-report pin. Full/runtime-cloudflared require independent companion binary and companion manifest pins; narrow runtime rejects any companion expectation. Exact reconstruction plus independently pinned SBOM identity digest is required by verify(). Reuse prior size limits and immutable bytes. No changes to existing generation, verifier, packaging or release scripts. Leaf file inventory only, not multi-platform baseline package coverage, SPDX full semantic/relationship validation, license correctness or independently authenticated companion binary origin. Source/build/record and expected pin authentication, approved license report generation and companion origin remain caller prerequisites; raw digest is not an external trust anchor.

Unit: four unittest methods PASS, 9 flavor/platform matrix cases and 48 semantic mutation cases (16 per flavor) with candidate SPDX/ZIP/inventory/manifest pins recomputed; missing/unexpected/duplicate file entry, duplicated SPDX ID/checksum, missing SHA256, SHA256/SHA1 mismatch, unsafe name, documentDescribes omissions/extras/duplicates and wrong flavor/version, plus independent pin, canonical identity and sidecar replacement negatives. Duplicate JSON keys are rejected by existing unique_object parser; duplicate file/ID/checksum cases tested independently. Actual fixture execution d108c367-271a-4213-b260-cdb832d58264 completed exit 0, 35 PASS rows. Reverified all 54 historical L6.4b evidence entries, bound three original archives; generated platform license reports from checked-in base/companion reports using existing builder twice (identical), existing SPDX file augmenter twice (identical, SHA1/SHA256), packaged all three actual local runtime binaries using existing verified release packager; new/historical sidecar replacement, old identity, license and companion pin negatives passed. Checked-in actual Cloudflared manifest copies equal and no-fetch build_cloudflared.sh --describe passed; packaged companion remains the explicit L6.4b test stub and test-only manifest, not actual pinned distribution binary. SPDX seed is file-inventory fixture, no Syft package scan or release attestation. Evidence /tmp/tunnel-l64c.V9y5mfer, SHA256SUMS 66/66 verified (manifest SHA-256 0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42), includes historical links, actual ZIPs, SPDX generated/repeated, license input/output, checked-in companion describe, manifests, logs and 3 source snapshots. Independently reconstructed all three new canonical identities from pinned evidence. Existing artifact_license_report_test.sh and release_archive_sbom_test.sh exit 0; full actual unittest module list (same prior scope, standalone image CLI not a unittest) 185/185 PASS 6.357s. Sequential full Go regression a14e0eef-4016-44cf-a087-2ecb029b095c confirmed nonblocking completed exit 0, 63 tested packages OK (including e2e 43.477s), 8 packages without tests; no re-launch. Historical REGRESSION-SHA256SUMS 9/9 verified (manifest SHA-256 8a0268d9882411efe4e609977da37a40d3f0f450cf110855c656c891e4cfcd01). Final review identified a weak duplicate-JSON-key test (empty expected inventory could yield unrelated ValueError); strengthened only scripts/sbom_provenance_test.py, leaving both implementation/actual fixture source snapshots byte-identical. Across all three flavors, valid inventory and capture controls pass; 9 duplicate-key mutations (document version, file name, nested checksum value) decode identically under ordinary last-key-wins JSON. Each direct parser call rejects exactly duplicate JSON key, and each fully re-pinned ZIP/inventory/manifest passes L6.4b verify before L6.4c rejects exactly duplicate JSON key. Isolated test 1/1 PASS (0.033s), all L6.4c unit methods 4/4 PASS (0.185s), complete existing Python unittest scope 185/185 PASS (6.411s) after test-only change; prior Go and shell results remain applicable, not duplicated. Final evidence /tmp/tunnel-l64c-final.MoRb2NTs: SHA256SUMS 8/8 (e436608dfdaeefb2af0e6b054bb8d4a06179de7ff037f832e4a77aca123acb3e), FINAL-SHA256SUMS 4/4 (8d44e5725ccc432c8a297ced0d19a8df7731059fbb8b909730f59f01726c05b0), includes independent historical manifest checks, reconstruction of 3 real archive identities (6/4/6 payload entries), Git review and test snapshot. Original 66-entry evidence unchanged. Final scoped Git diff review includes the three untracked L6.4c sources and existing prepare_sbom_source_test.py legacy-path isolation; tracked diff and untracked L6.4c whitespace checks pass. No commit, push, production change or expanded release trust claim. No image smoke, source acquisition, authentic companion build, Syft generation, or production release acceptance. L6.4c OPEN, L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4d — Integrated artifact provenance acceptance (2026-12-21, scoped final regression accepted; OPEN)

ROADMAP L6.4 scope: bind each runtime flavor to source/build/config, binary SHA-256, archive manifest/inventory, embedded/downloadable SBOM and license/companion evidence; distinguish rebuild identity; no release publication. New opt-in scripts/integrated_artifact_provenance.py uses frozen expectation and immutable input bytes, independently approved digest pins, key and challenge, canonical L6.4a record cross-links, exact L6.4c verify (which reconstructs L6.4b archive and actual member contents) and a bounded length-framed stdin bridge scripts/integratedartifactverify to the actual Go artifactprovenance.Verify / runtimeconfig signed config verifier (static Go metadata, no offered binary execution or path reopen). Caller supplies independently trusted helper executable; no second resolver, no production launch/build/release path changes. Per-exchange canonical schema-1 record binds flavor, source/build/config/binary/artifact/archive/manifest/inventory/SBOM/identity digests, verified license/companion evidence, challenge, collector key digest and signed config digest. Verify requires independent record pin and exact reconstruction. Replay admission guarded by one lock; downstream checks and record comparison precede Go verification, accepted only after all gates; invalid attempts do not consume the exchange. Fresh challenge changes exchange identity, not stable L6.4a identity; external allocation/freshness across instances/processes remains mandatory (not durable replay database). Source/build semantic reconstruction and pin origin are caller prerequisites, not independently authenticated by the bridge; trusted helper/key and immutable inputs remain caller responsibility. No claim of live runtime attestation, sealed build, authentic companion acquisition, Syft package completeness, license correctness, external release authority or L7 rollback.

Local fixture execution bc9aae4f-957c-4dd2-9017-c00cab1483dc exit 0; helper and fixture signer build exit 0; Go length-frame tests PASS (boundary, truncated, invalid header). 126 PASS log rows (includes historical manifest/input snapshots) with all three original real Linux ARM64 binaries and archive leaves, 9 individual evidence replacement types per flavor, 6 directed full-chain and 6 directed signed-config cross-flavor replacements, independent pins, flavor, license/companion pin, canonical exchange, wrong collector key, late failure/retry, repeated/concurrent single acceptance, cross-challenge replay. Actual new runtime build with existing source/build capture and verify, no-fetch host environment, static metadata/version verification and unchanged source snapshot. Original and alternate binaries are byte-identical (SHA-256 1ac7cb5f735577c5ff40d7976d3ec0c188f049da3d60f09abd129510f1c11b67) but distinct source/build pins (original build 75666deb22d16a255b066c9f5f77eda8f4896894233778491b83f6e90223b21a, alternate build 051c6c1fc03a53337a5767f27e697a8b2bbf494c0f644295fd9f4d3d0dee760b). Alternate original packager/license/augmenter outputs and separately generated local fixture signature accepted; cross-build signed evidence/whole chain/build replacement rejected in both directions, old exchange record rejected. This is a different source/build record, not distinct executable bytes. Supplementary actual historical L6.4b versus L6.4c archive-only fixture adds 85 PASS rows (includes snapshots), all 3 flavors same artifact but distinct archive/SBOM exchange, both directions full leaf and downloadable SBOM replacements and old/new exchange record mismatch. Isolated fixture instances deliberately repeat recorded challenge only to isolate leaf checks; real callers must allocate fresh challenges. Supplementary fixture source added after alternate build snapshot; preserved separately. Companion remains explicit stub, local fixture key, leaf-only SPDX and dirty source. No additional production authority.

Evidence /tmp/tunnel-l64d.HrWkmj66: SHA256SUMS 44/44 (f503cedfb1b77201988c2fb8f537fb984d96de1987cffb6962b66db287301e6f); ARCHIVE-ONLY-SHA256SUMS 15/15 (ff8285e42bfa8ac5468babc6789091694dc882754f8210985a4f316f5a85641d); REVIEW-SHA256SUMS 4/4 (6b523e9697a5a7b11908cbcf79ebe6915c35d23c1a6d63f6b3df041b2e53520a). All 12 historical L6.4a/b/c manifests including earlier failed L6.4b evidence verified, 223/223 entries. Scoped Git tracked diff and six new untracked source whitespace checks, gofmt, implementation and fixture snapshots exact matches. Existing full Python unittest scope 185/185 PASS 6.166s, existing license and archive shell regressions exit 0; targeted race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. Sequential full Go regression c5ea854a-0a78-49be-9bd0-807cf6a8d28f confirmed nonblocking completed exit 0 without replay/relaunch: 64 passing tested packages, 9 packages without tests, zero failures; E2E 47.350s. REGRESSION-SHA256SUMS 11/11 (cc65019ea452e90234c017afa912fe4f98a8433212fa941a450971f18c623dc3), FINAL-SHA256SUMS 5/5 (965265e26fe43718867b7b3f391794c84a90e563f41d883aa49e7cf624d899d3); all 79 current manifest entries verified, all recorded exits 0. No actual regression failures required repair. Scoped local acceptance PASS, OPEN by design. No test timeout increase, new skip, commit, push, service or release change. L6.4d OPEN, L6.4c OPEN, L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.5a — Negative verification, integrated authority and helper boundary (2026-12-21, scoped regression accepted; OPEN)

ROADMAP L6.5 inventory: L6.1 exact canonical source reconstruction, raw/index/HEAD/dirty and missing-input negatives exist (double-pass is not hostile ABA/atomic snapshot proof). L6.2a environment/toolchain/flags/metadata/version, L6.2b selected module graph/namespace/cache ZIP and h1, L6.2c generated UI/CAS/index/asset negatives exist; full dependency graph, Node patch mismatch, full Node closure and external SRI remain. L6.2d admission/generation/receipt/capacity/mount/containment/transaction/shutdown/fault recovery scope retained, no rerun of deferred L6.2d.5d real offline runtime build (ENOSPC). L6.3a-e precedence/redaction/consumer/signed config/challenge/cross-context negatives exist. L6.4a-d static binary metadata, across flavor/build, archive inventory and SPDX duplicate/replace/re-pin, license/companion pins, canonical record and local single acceptance exist. Gap selected for L6.5a: independently re-pinned ambiguous source/build encoding and internal lock/dirty/exclusion contradictions, transport header grammar, and helper mutable path/copy/fail-closed boundary. Prior trusted-helper and source/build semantic approval assumptions were explicit; prior acceptance tests demonstrate why those prerequisites matter, not a production exploit claim.

Implemented L6.5a in scripts/integrated_artifact_provenance.py: exact canonical source/build encoding using existing source_provenance.verify_manifest plus unique_object, strict observed schema/effective string and allowlisted environment keys, source/build digest cross-link and tracked go.mod/go.sum inventory SHA links, missing lock and dirty=false/untracked or contradictory exclusions rejected. Not a second source inventory/build resolver; independent external Git/build reconstruction and trust-root authorization remain required. Direct Go L6.4a and L6.3d entrypoints retain their previously approved source/build prerequisites. Bridge header scripts/integratedartifactverify now enforces exact eight keys and rejects duplicate/case alias/null/empty/missing/unknown/trailing tokens; no alternate interpretation. New opt-in Verifier API requires independently authorized helper SHA-256 alongside absolute helper path (existing local fixture callers updated; no production callers or routes). Read bounded regular-file snapshot with no-follow/nonblocking and pre/post identity, compare pin; each execution uses Linux sealed memfd with WRITE/GROW/SHRINK/SEAL checks, descriptor execution through /proc/self/fd, empty inherited environment, close descriptor on success/failure. No fallback on unavailable seal/exec. Caller still authenticates the helper and host/kernel/runtime; fixture helper CGO_ENABLED=0 static Linux ARM64 only, not a portable launcher/sandbox or proof of external trust. Explicit no copy/deepcopy/pickle verifier state; single instance lock and external fresh challenge policy retained.

New scripts/negative_authority_fixture.py executes historical verifier snapshot against controlled, fully re-pinned and locally re-signed evidence, then same complete chain on hardened verifier. Original pass d50014f8-5f1e-4d87-80a7-18e61f3f05e9 exit 0, 6 semantic gaps demonstrated; final extension 0cbb5ff1-be65-4236-b189-d407aaab8667 exit 0, 64 PASS rows (including manifest/input snapshot checks). Nine fully re-pinned historical acceptances now explicitly rejected: duplicate source/build key, noncanonical build JSON, null effective field, unapproved env field, lock hash mismatch, missing source lock, dirty-state contradiction, contradictory exclusion. Real same runtime binary, existing archive/SBOM bytes, actual fixture collector signer and recomputed artifact/manifest/SBOM identities, not unrelated bad pin rejection. Duplicate controls last-key-wins equal. Prior path replacement accepted malformed signed binding only with controlled impostor executable, hardened path pre-snapshot wrong pin rejected and post-snapshot pathname/in-place mutation cannot alter verified helper bytes, valid exchange retry works. Symlink/FIFO/missing/wrong digest, sealed execution unavailable, copy/deepcopy/pickle and replay rejections passed. Header test 3 methods, 11 named subtests (4 frame, 7 header) PASS. Existing L6.4d real three-flavor integration rerun 126 PASS rows including new actual runtime build, fresh challenge and concurrency; actual archive-only rerun 85 PASS rows. Both use hardened helper contract. No original historical evidence overwritten.

Evidence initial /tmp/tunnel-l65.m6pv7p69 SHA256SUMS 70/70 (8908ba0871dd243a3733d75948e85c63b47654435243d4d4f7f0b1ab756bafc4); final /tmp/tunnel-l65-final.IJDFNNAg SHA256SUMS 129/129 (3f655566a7d4c4d88fedceed160d66305d401991b80245eca583c1d1908ccf56); REGRESSION-SHA256SUMS 11/11 (4281d6c8fd3243b9606f6ed723a7052651f15ad8f565dacdef969aed2c3cde2d); FINAL-SHA256SUMS 4/4 (7942abc0d0f72e1b82305277391fc20a3f8b8d96b732d7b565de18fece4957a4). Selected L6.1 final, L6.2a/b/c final, L6.2d final review, L6.3e and L6.4d 13 historical manifests 175/175 entries verified, including live unchanged L6.1/2 source references. Scoped untracked diff, gofmt and exact current source snapshots pass. Full regression 4d3559e5-7a9c-46dc-b18e-b5db88fc7032 confirmed getExecution completed exit 0, Go 64 tested packages PASS, 9 no tests, E2E 47.239s, Python 185/185 PASS 6.559s, license/archive shell exit 0, targeted Race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. All recorded exits 0; no test timeout increase/new skip, no duplicate execution, no commit/push/restart/release. L6.5a scoped local verification PASS, L6.5 OPEN; remaining L6.5 broader cross-layer external pin/collector origin, persistent challenge freshness across lifetimes/restarts, host/path ABA and external source/build closure, helper portability/resource/deployment policy and production release gate not claimed. Authentic Cloudflared and full Syft/package/license semantics remain unverified. L6.2d.5d DEFERRED, L6.2d OPEN, L6.2e OPEN, L6.3 OPEN, L6.4 OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged, L7 rollback not started.

### L6.5b — Replay and external authority boundary (2026-12-21, scoped final regression accepted; OPEN)

ROADMAP L6.5 and L6.3d/L6.4a/L6.4d/L6.5a review: previously single-instance successful acceptance and externally fresh challenge contract; no persistent replay ledger. New opt-in scripts/external_artifact_authority.py implements a private local SQLite registry with explicit trusted provisioning (exclusive create, mode 0600 in owner-only directory, directory fsync), independent registry ID, root public key digest and helper executable digest. Reopen existing mode=rw only, meta identity rechecked per connection, DELETE rollback journal and synchronous FULL, no automatic create/recovery/reset or overwrite. Signed canonical schema-1 grant contains registry ID, complete L6.4d expectation (all source/build/config/binary/archive/inventory/SBOM/license/companion pins, collector key and challenge), and pinned helper digest; exact fields, canonical reconstruction, independently pinned external root distinct from collector, separate Ed25519 domain tunnel-client/external-artifact-authority/v1. Grant signature via new strict framed --verify-grant mode of existing independently pinned sealed Go helper; no new crypto dependency, no production signing oracle. Root key provisioned out of band; signer fixture only. Registration requires actual signature, challenge unique within registry across flavor/build/key, never overwrites. Acceptance API takes only challenge selector and actual inputs, obtains all expectations and collector key from registered signed grant (not caller-offered evidence), rechecks root signature, reuses entire L6.5a integrated verifier, then atomically CAS on exact challenge/grant/signature and NULL accepted digest inside BEGIN IMMEDIATE. Commit before returning canonical result. Failed verification cannot consume; concurrent processes one successful commit; crash before COMMIT rolls back and permits retry, crash after COMMIT/before delivery consumes permanently (no redelivery, no exactly-once delivery claim). State stores digest of accepted record and grant, not secrets or raw artifact. No mutable evidence path from untrusted inputs, no changes to Runtime/Release production paths. Independent root/key authority is cryptographic and API separation; OS-private registry is local trust prerequisite, not privileged same-UID isolation.

Local actual fixture scripts/external_authority_fixture.py and scripts/external_authority_fault_fixture.py: primary 72 PASS rows including historical pins/snapshots, supplemental 62 PASS rows; real historical Linux ARM64 runtime binary/archives and collector signer, separate deterministic external test key, independently pinned static Go helper. Unknown grant/collector forged root grant, tampered/changed/noncanonical grant, wrong root/registry/helper, same root/collector, duplicate registration before and after consumption, cross-registry grant and evidence replacement, missing DB no recreation, symlink, all fail closed. Actual two independent Python worker processes reach deterministic post-verification/pre-CAS barrier, one commits, other rejected; new process replay rejected. Actual process os._exit 72 before executing COMMIT after UPDATE, next process accepts; os._exit 73 after COMMIT before return, next process rejects; persistent exact record digest, 4 consumed entries and SQLite integrity_check pass. Supplemental all three flavors accepted from externally signed grants, 6 directed cross-flavor evidence rejections and durable replay, real worker barrier with deliberately privileged fixture substitution of a differently signed grant during verification, exact CAS refuses stale verdict with no consumption, controlled restore permits valid retry, corrupt DB not recreated, hardlink and broad permissions rejected. Supplemental final 4 consumed entries. Go bridge tests cover independent root domain, wrong key, changed grant, wrong domain, trailing frame, truncated signature. Process restart actually exercised; host power-loss/reboot, distributed coordination, malicious host/same UID, filesystem snapshot/backup rollback or deliberate registry deletion/reprovision with reused ID are NOT protected/verified. Registry must remain durable and be treated as non-rollback state; key rotation/registry migration and external authenticated provisioning policy remain future work. This is not production authority or durable Byzantine storage; old single-instance verifier remains usable for scoped historical fixtures only and does not gain ledger guarantees unless wrapped.

Evidence /tmp/tunnel-l65b.KzAS2cLn: SHA256SUMS 55/55 (c08a9e8d7a8158762f127d7ef06b07d237ef9a3f07fdae23744f1e9a5b63b499), SUPPLEMENTAL-SHA256SUMS 24/24 (d92e77dd3c61efed85f349ea2be537c8aa149680952045aeb1050e1867fa9ae5), REVIEW-SHA256SUMS 4/4 (4de1bfbd7c4c9ceb6b20f063a1562c4febf2c0ea845822d87deaf4f1a619a4e7), L6.4d/L6.5a 9 historical manifests 293/293 verified; registry snapshots, grants/signatures, worker logs, source snapshots, exact scoped Git diff/gofmt/untracked whitespace review preserved. Actual L6.5a negative fixture rerun 64 PASS rows, L6.4d integration 126 PASS rows, historical archive-only 85 PASS rows using new helper, no regression of existing API by default. Python full 185/185 PASS 6.427s; license/archive shell PASS; race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. Full Go regression e7d07919-ce62-4981-a545-907e54a395a0 nonblocking getExecution completed exit 0, no duplicate execution; 64 tested packages PASS, 10 packages without tests, E2E 48.572s, zero failures. REGRESSION-SHA256SUMS 134/134 (39b7a3fa579e42fd3d135c6e489af63bebff5fd27c1257f87d371aa57e989760); FINAL-SHA256SUMS 5/5 (2186983f206cf38c23624841e6562bd2107214d8b666ba2672e794ef685123ce). Current 222/222 manifest entries verified, all recorded exits zero except explicitly expected worker negative/crash exits. Local acceptance PASS, OPEN by design. Returned canonical record is the L6.4d record; durable acceptance proof depends on trusted registry plus signed grant, no separately signed external acceptance receipt. Registry grows with retained challenges (no expiry/pruning/production capacity policy); unique registry IDs and unpredictable challenges remain external issuer responsibility. No skip/timeout increase, commit/push/restart or production changes. L6.5b scoped local acceptance OPEN, L6.5 OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, L6.2e OPEN, Production NO-GO; FUSE54 unchanged; Serialized default/Experimental opt-in unchanged; L7 not started.

### L6.5c — Durable Authority Lifecycle (2026-12-21, scoped local acceptance; OPEN)

Local reference implementation: bounded registry (4096 retained challenges, no pruning), canonical snapshot, independently supplied checkpoint digest, opt-in guarded acceptance, separate receipt domain and pinned receipt key, reference SQLite checkpoint store with CAS and retirement, durable key generation and dual Ed25519 rotation signatures. Keyed store checks current generation and transition signature inside its transaction. Actual local fixtures cover capacity, tampered consumed state, store lifecycle, real rotation and transition signatures, receipt domain separation, stale key rejection, retired rotation rejection, independent process rotation CAS (one accepts, one rejects), fresh process stale rotation rejection. Full regression execution 73aef6c4-12ee-40c4-8c6d-c3b2a84a6216 exit 0: Python 188/188 7.670s, Go full PASS E2E 44.351s, race x3 PASS, license/archive PASS. Evidence /tmp/tunnel-l65c-final.ZATCE60w; SHA256SUMS 7518342729ad47dc83283f995a4f0b38fa391be8c14ad794752aa15678b34f48; PROCESS-SHA256SUMS b0ce3b888ed6b5f4a2d70a3d3d1125aa8aa3fbd368518ff66b624c9132fc9180.

Scope limitations: reference store is not independent anti-rollback hardware or remote authority; simultaneous rollback not protected. Guarded acceptance and keyed store are not yet end-to-end integrated (transition signature/generation delivery mismatch); legacy API bypass, independently authenticated provisioning, root rotation of L6.5b grants, permanent old-key revocation, actual concurrent barrier at CAS, crash recovery across local/external commits and production deployment remain OPEN. Process fixture starts independent workers but does not prove simultaneous CAS arrival. No production claim. L6.2d.5d DEFERRED; L6.2d/L6.2e/L6.3/L6.4/L6.5 OPEN; Production NO-GO. No commit/push/restart or test timeout increase/new skip.

### L6.5c — Integration Hardening / dual COMMIT recovery (2026-12-21; OPEN)

Durable pending journal, keyed transition authorization, external receipt persistence, separate normal replay rejection and authenticated recovery, legacy consume guard, and retired key reuse rejection implemented locally. Regression 6ea2d4c4-d4dd-46d6-8bc4-5f7c9ab3d1d4 exit 0: Python 189/189 (10.143s), Go full/E2E 45.830s, race x3 and license/archive PASS. Supplemental actual fork/os._exit(73) faults before and after external COMMIT, plus exception faults, wrong signature rejection and parent recovery PASS (5.373s). Evidence /tmp/tunnel-l65c-dual.yjVBpvKd; SHA256SUMS efdb503fd5b09d4498e436d91f5ef6004ba0409ff04d590d15bdbbc3d4f0d6aa; CRASH-SHA256SUMS 1084d92e857fbb3e5a53836bb185de13129fec9ba2b5cb299a8d64a32d13af35.
Limitations: parent recovery reopens database but is not a fresh exec; receipt delivery after final local COMMIT is not guaranteed; authorization callback and receipt key provisioning remain trusted; legacy registration can change snapshot while pending; cross-generation pending recovery, Grant Root Rotation, migration and true CAS barrier remain OPEN. No independent anti-rollback root. L6.2d.5d DEFERRED; all prior OPEN unchanged; Production NO-GO.

### L6.5c — Guarded root rotation and checkpoint migration (2026-12-21, OPEN)

Guarded rotation validates signatures from both roots over an operation-specific canonical payload. One local SQLite transaction updates the root and generation, retains revoked grant tombstones and root history, and persists the exact migration transition. The checkpoint snapshot commits to the root generation and history once present. Recovery opens the registry with the independently authorized new root and uses the existing authenticated checkpoint recovery path. The checkpoint store requires a valid signature from its current transition authority. The local journal clears after verification of the pinned receipt signature.

The Linux fixture covers the successful path, forced process exit after local commit, forced process exit after external commit, and recovery via fresh subprocess execution. The externally committed case also rotates the checkpoint transition key, rejects the stale signature, and retrieves the one persisted receipt under the new generation. Two workers reach a pipe barrier after signature verification and immediately before BEGIN IMMEDIATE. One commits and the other hits the pending journal guard after acquiring the writer lock. This exercises the writer race and pending fence, with the losing request stopping before the SQL CAS. The provisioned checkpoint store is a local reference requiring independently managed storage, signing and authorization. Simultaneous rollback of both stores and guaranteed delivery after the final local commit remain outside this acceptance. L6.2d.5d DEFERRED. L6.5c and prior OPEN stages remain OPEN. Production NO-GO.

Regression dfbfc6ba-d794-41d1-af50-87c3db38e7b6 completed with exit 0. Python 191 tests passed. Go full regression passed with E2E 47.428s. Targeted race x3 and license/archive tests passed. Evidence /tmp/tunnel-l65c-migration.Sr4EXpsc. SHA256SUMS 19 entries verified, digest ed592143f069f402d6404b98c4ebeac962526d72b7e8dc9c8e66b29cfc9e1b97.

### L6.5c — Final local acceptance (2026-12-21, OPEN)

The checkpoint writer race starts two independently signed transitions at the same checkpoint. Both reach BEGIN IMMEDIATE via a deterministic barrier. The actual SQL UPDATE reports one row for the winner and zero for the loser. Receipt delivery stores the exact record and pinned-key signature in the same local transaction that clears the pending journal. A fresh process exits after that transaction and before returning a reply. The caller subsequently retrieves the same committed receipt without another external transition. The root is rechecked inside the delivery transaction, so a pre-opened connection cannot authorize delivery under a retired root. The fixture also checks wrong record identity and retirement rejection.

Authority review. Delivery requires a trusted caller, an independently known record digest, the pinned receipt key, and a current checkpoint from the configured authority. The recovery API assumes caller authentication at the transport boundary. Both the original response and retries carry the same receipt. Applications must deduplicate delivery. The implementation caps retained delivery rows at 8192, preserves old receipts, and rejects new staging at the cap. The local reference store still requires independently controlled storage and authorization for an anti-rollback deployment. Simultaneous rollback of both stores remains outside scope. L6.2d.5d DEFERRED. L6.5c and existing OPEN stages remain OPEN. Production NO-GO.

Regression af9f757f-6602-4d56-b14c-74df84ea927b completed with exit 0. Full Go E2E 48.904s, targeted race x3, and license/archive passed. After the Python root-fence change, full Python 193 tests passed under 114c9f48-081e-4c91-8b0d-639262ec9f60. Final specialized suite of three tests passed, including the additional pre-opened-connection fixture. Go sources were unchanged by that review. Evidence /tmp/tunnel-l65c-acceptance.iYHqAEZW.

### L6.5c — Final review and local closure

The scoped Linux ARM64 reference lifecycle is CLOSED locally. Older entries record the status of their respective runs. Guarded acceptance, rotation, pending recovery and receipt redelivery now recheck the root under the SQLite writer lock. A connection opened before rotation cannot authorize pending recovery or receipt redelivery after rotation. The writer race rejects stale authority before mutation. The separate SQL writer fixture still proves one successful update and a zero-row CAS loser. Committed receipt recovery remains at-most-once acceptance with repeatable retrieval by an authenticated caller.

Production remains NO-GO. Release admission still requires verified sealed offline build and output provenance (L6.2d.5d DEFERRED), external trust-root and signing operations, independently maintained anti-rollback checkpoint state, authenticated receipt delivery with deduplication, and retention/capacity policy. Production platform, hosted runtime and upstream cancellation/ACK acceptance remain subject to M5.8. Serialized default, Experimental opt-in and FUSE54 disposition are unchanged. Other OPEN and DEFERRED milestones retain their existing status.

L7 isolated rollback rehearsal preflight started. The checked L6.4b and L6.4c archives have distinct package hashes but their embedded runtime SHA-256 is identical. The L6.4a rebuild and L6.4d alternate runtime also match those executable bytes. The rehearsal needs separately admitted current and previous executables, independently pinned provenance and an isolated recovery target. No restore or deployment was performed.

Evidence /tmp/tunnel-l65c-close.bhuQTNlK. Historical verification covered 33 manifests and 623 matching entries. Python full rerun passed 194 tests after updating the race fixture to assert the new stale-root rejection. Initial full Go failed TestBridgeUnexpectedExitSetsRetryDelay on an error-text mismatch. Its isolated test and full uncached rerun passed without Go source changes. E2E 44.424s, targeted race x3, license report and archive checks passed. Original failed runs and manifest are retained. VERIFIED-RUN-SHA256SUMS verifies the original preflight prefix under its own filename and FINAL-SHA256SUMS pins the expanded preflight log separately.

### L7 — Isolated activation rehearsal (OPEN)
Local fixture verifies distinct binary pins, version smoke, atomic symlink replacement and directory fsync, process exit before/after replacement, retry and wrong-pin rejection. Evidence /tmp/tunnel-l7-activation.lGaacsN2. Previous binary is a local committed-source build, not independently signed release admission. No durable transaction journal, service health validation, concurrent activation or power-loss acceptance yet. Production NO-GO; no production changes.

### L7 — Durable rollback journal (scoped local fixture; OPEN)
Implemented rollback_transaction.py with fsynced journal replacement, flock serialization, generation check, Ed25519 fixture admission, precommit restoration and postcommit recovery. Actual process exits at journal, switch and commit boundaries passed; stale generation, injected health failure and invalid signature rejected. Evidence /tmp/tunnel-l7-journal.mnW9h8DN. Health probe is executable --version, not service readiness. Fixture signing key is locally generated; independent production provenance admission, concurrent writer fixture, immutable input handling and full regression remain pending. Production NO-GO.

### L7 — Writer and artifact admission acceptance (OPEN)

Linux local fixture uses two forked writers released from a held flock with the same expected generation. One commits and the other rejects a stale generation. The verifier captures the configured public key, verifies the exact manifest snapshot, checks a regular-file binary snapshot against the signed digest and runs the probe from a sealed memfd. Fixture checks pathname replacement and sealed write rejection. The active symlink still refers to a private filesystem slot whose integrity depends on operator control. Test keys are local and no external signer is established.

Separate Fx E2E launched both existing pinned Runtime binaries against the existing loopback Mock Tunnel Service and MCP server. Health surface, successful poll and MCP tool delivery passed for both. This service test is separate from the transactional smoke probe. Evidence /tmp/tunnel-l7-boundary.JIfPty4T. Production NO-GO. L7 OPEN.

### L7 — Transactional Fx probe (OPEN)
Actual loopback Fx health, polling and MCP delivery now gate transaction commit through a sealed executable snapshot. Optional independent public-key digest pin, same admitted bytes for probe, post-probe admission comparison and exception recovery added. Two local integration tests passed, including injected double health failure preserving pending journal and successful subsequent real Fx recovery. Evidence /tmp/tunnel-l7-integrated.GGVOuMxs. Active symlink remains mutable after commit; post-probe check is not a complete TOCTOU solution. Key pin is optional for legacy fixture and signer is local; external provenance authority remains pending. Production NO-GO.

### L7 — Verified object activation (OPEN)

The local rehearsal requires an independently supplied SHA-256 public-key pin and verifies signed manifests before storing content-addressed objects. Journal identity selects the object, and each execution re-verifies it before sealing executable bytes in a memfd. The active symlink is advisory and is never used as the execution authority. Read-only object files are not a hardware or filesystem immutability guarantee. The journal and directory require trusted ownership. Fixture signing keys reside outside the transaction directory and are used by a separate OpenSSL process. Production signer provisioning and external trust-root operations remain deployment gates.

Fx fixtures cover startup failure, automatic rollback, double failure with pending recovery, crash points, symlink substitution and object corruption. Evidence: /tmp/tunnel-l7-storage.7VsoJ2DY. Production NO-GO.

L7 verification: 2 specialist tests, full Python regression (project Python 3.11 venv) and go test ./... passed. Evidence /tmp/tunnel-l7-storage.7VsoJ2DY/FINAL-SHA256SUMS. Earlier environment and fixture failures are retained. L7 OPEN; Production NO-GO.

### L7 — External Authority & Protected Storage (OPEN)

`protected_rollback.py` binds each journal update to a writer-signed envelope and a CAS in the L6.5 CheckpointStore. `rollback_authority.py` runs the authority adapter separately over a replaceable request transport. The client pins an independent Ed25519 receipt key and verifies nonce-bound checkpoint reads and exact transition receipts. The artifact, writer and receipt keys must be distinct. Provision the checkpoint explicitly with `CheckpointStore.provision` and the L7 genesis digest. The server configuration and receipt private key belong to the authority principal. Writer signing is an injected trusted capability.

Journal updates persist a signed pending envelope before external CAS and then commit locally. Recovery reconciles only authenticated envelopes against the fresh checkpoint. Restoring a local journal alone fails closed. Restoring the authority database itself requires a separately protected external trust root and operational controls. The reference SQLite store provides durable CAS and does not provide hardware anti-rollback. Local test processes share a UID and do not establish production isolation.

Objects are content-addressed, authenticated on every read and executed only as sealed memfd snapshots. Read-only files alone do not prevent privileged replacement. Collection requires the writer lock, refuses pending transactions, retains the active object and explicit retained IDs, and resumes detached trash and staging cleanup after crashes. Capacity exhaustion fails closed. Production deployment requires protected directories, separate principals and an authenticated transport with independently provisioned pins.

Fixtures cover concurrent external CAS, local writers, signature and nonce substitution, journal replay, object corruption and crashes at journal, staging and collection boundaries. Evidence: /tmp/tunnel-l7-authority.wnkgnvpw. Production NO-GO.

L7 scoped verification passed: 6 specialist fixtures, 202 Python tests and go test ./.... Evidence /tmp/tunnel-l7-authority.wnkgnvpw/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO. Independent host deployment remains unverified.

### L7 — Independent Trust Boundary (OPEN)

The Linux fixture maps the caller and a subordinate UID in a user namespace using newuidmap and newgidmap. It drops capabilities and sets no-new-privileges before testing client access. The authority owns its private directory and socket directory. Kernel SO_PEERCRED checks both peers, with pinned Ed25519 writer requests and receipt responses. The client cannot read the receipt private key, write the checkpoint database or protected object fixture, or replace the socket.

The isolated fixture exercises real authority shutdown, lost response after durable commit, fresh-nonce replay rejection, substituted writer signatures, competing processes, capacity exhaustion and crash recovery. The authority uses the existing L6.5 CheckpointStore. Local execution remains sealed and digest-verified. The fixture does not establish a separate host or hardware anti-rollback root. The socket server is a local reference implementation and needs production resource isolation against stalled peers, protected executable deployment and independent key provisioning.

Evidence: /tmp/tunnel-l7-uid-acceptance.17HSvmz0. Production NO-GO.

L7 scoped acceptance passed. Non-cached Go regression exposed a Codex bridge exit-status race; normalized the terminal exit status and passed 20 focused repetitions and the full go test -count=1 ./... run. Python 202 tests and cross-UID fixture passed. Evidence /tmp/tunnel-l7-uid-acceptance.17HSvmz0/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 — Authority Resource Isolation and Production Gates (OPEN)

The Unix transport limits admitted connections, worker processes and frame sizes. A monotonic request deadline bounds partial frames and blocked workers. Shutdown reaps worker process groups. A parent-death signal covers supervisor crashes. Kernel peer credentials and signed requests and receipts remain mandatory. A stalled peer can occupy an admission slot until its deadline, so production needs independent rate limiting and host resource controls.

The cross-UID fixture executes a pinned deployment from a third UID's read-only code tree using isolated Python. The trusted provisioner must protect every ancestor, interpreter, dependencies and manifest pin. Local UID isolation is verified. Separate host operation and production key custody remain unverified.

Offline checkpoint repair requires an exclusive service lease, a protected backup, and an independently pinned signed latest anchor. SQLite integrity, schema and the signed receipt chain are verified before atomic replacement. Corrupt or stale backups fail closed. Recovery requires independent anchor custody and operator review of sidecars. Local SQLite is not a hardware anti-rollback root.

Fixtures cover partial frames, capacity, blocked workers, shutdown, supervisor and authority crashes, lost replies, corruption, double faults and cross-UID permissions. Go response-size preflight now uses a fast path for unescaped strings after a race-detector timeout exposed linear per-byte overhead. Evidence: /tmp/tunnel-l7-resource.A5Dksacv. Production NO-GO.

L7 scoped acceptance passed: isolated UID deployment, 208 Python tests, Go race and full non-cached regression. Prior race failures and focused retests are retained. Evidence /tmp/tunnel-l7-resource.A5Dksacv/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 — Production Deployment Readiness & Operational Recovery (OPEN)

The systemd template specifies memory, swap, task, CPU and file-descriptor limits, a restricted process environment, a protected code tree and a systemd credential. The service checks effective kernel controls and refuses startup when any required control is missing. The template is uninstalled. A disposable user unit verified memory, swap, task, descriptor and privilege limits, including a kernel task exhaustion test. This host does not delegate the CPU controller to the user manager. The CPU gate therefore remains unverified for a system service.

Stage the explicit code inventory with `authority_deployment.py`. An independent administrator must review and pin the canonical manifest, install root-owned code under /opt/tunnel-authority, and provision the root-owned configuration and absolute-path SHA-256 manifest under /etc/tunnel-authority. Protect all ancestors, interpreter and dependencies. The service verifies the manifest, ownership and effective controls. The client needs socket group access without write access to the service directory.

Provision the checkpoint and trust genesis in the service-owned private state directory. Independently pin the genesis and current trust head in the root configuration. The receipt private key is supplied by systemd credentials. Writer and receipt keys must be held independently. Offline rotation requires the service lease, dual signatures from old and new keys over the registry, role, generation and checkpoint, and an independently updated head pin. Retired keys cannot be reused. Update client pins and credentials independently before restarting the isolated service. A failed pin update blocks startup. Receipt history is verified against the signed rotation epochs.

Offline recovery requires a protected backup, a signed latest anchor and an independently held anchor digest. Startup checks the configured minimum checkpoint anchor against the signed history. Recovery verifies integrity, schema, receipt epochs and the anchor before atomic replacement. The receipt and database capacities fail closed at 4096 transitions and 16384 4-KiB pages. Capacity expansion and historical archival require an approved migration. Sidecar recovery and key loss require operator intervention.

Production gates remain OPEN for independent host and key custody, continuously witnessed latest anchors, CPU enforcement under the system manager, filesystem quota and backup retention, and an off-host disaster recovery drill. The local fixture does not establish a separate physical trust root. Production NO-GO. Evidence: /tmp/tunnel-l7-readiness.oE4jijl6.

L7 scoped readiness verification passed: host fixture, unit syntax, cross-UID isolation, Python regression, Go race and non-cached regression. The host fixture explicitly blocked the CPU production gate. Evidence /tmp/tunnel-l7-readiness.oE4jijl6/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 independent witness and disaster recovery

The authority requires a separately pinned Ed25519 witness and SSH host key. The witness verifies authority-signed transitions and commits its own monotonic checkpoint before a successful response is delivered. A lost response is reconciled against the signed history on the next authenticated request. A stale local database fails closed. The witness itself needs independent administrative custody and an independently retained checkpoint floor. Its own storage cannot establish a newer external floor after total rollback.

Provision the root-owned code manifest and configuration on each host independently. Use a dedicated SSH account with a forced command invoking /usr/bin/python3.11 -I -B /opt/tunnel-authority/authority_witness_service.py and the root-owned witness configuration. Restrict the authorized key to that command, disable forwarding and PTY, and pin known_hosts out of band. The authority uses systemd credentials for the receipt and SSH keys. The v2 offline recovery root must remain independently held. Rotation requires the current witness anchor and old/new signatures, or recovery/new signatures for a lost active key. Update the witness trust head and authority pins independently while the service is stopped. Witness-key rollover now supports recovery-root-authorized rotation and historical anchor verification. Recovery of a lost recovery root requires separate provisioning and review.

Mount a dedicated private state filesystem with a bounded total size (maximum 128 MiB, at least 8 MiB available at startup). The service rejects a shared root filesystem. Systemd enforces CPU, memory, swap, tasks and file descriptor limits. SQLite receipt and page capacities remain bounded. Capacity exhaustion fails closed. Offline vault operations require exclusive state access. Export bundles contain no private keys. Transfer them to a separately administered vault through an approved secure channel and retain at least two verified copies. Import verifies the independently supplied identity, database digest and witness signature. Restore requires a fresh independently pinned witness frame matching the backup exactly. A stale backup cannot restore a newer checkpoint. Retain the offline recovery key separately and rehearse recovery on an actual second host.

Local tests and evidence: /tmp/tunnel-l7-closure.vOuamDU5. User-service memory and PID controls were exercised. System CPU enforcement, production filesystem quota enforcement, physical host separation and off-host restore are outstanding gates. A private 16 MiB tmpfs drill returned kernel ENOSPC and verified reserve recovery. SQLite full and /dev/full exercise storage errors locally and do not establish filesystem quota enforcement. Production NO-GO.

L7 verification: 10 focused disaster-recovery tests and 220 Python tests passed. Go race and full non-cached regression passed. Local tmpfs ENOSPC and memory/PID enforcement passed. System CPU, production filesystem quota and actual off-host recovery remain unverified. Evidence /tmp/tunnel-l7-closure.vOuamDU5/FINAL-SHA256SUMS. Production NO-GO.

### L7 system-level acceptance and disaster recovery

An isolated systemd system service verified CPUQuota=50% through cpu.stat throttling, with memory, task, swap and descriptor limits enforced. A private ext4 loop image reached ENOSPC and retained its sentinel across remount. The separate ext4 user-quota mount failed with ESRCH. This host reports quota_v2 and quota_tree modules missing. The bounded-image result does not establish EDQUOT enforcement.

Witness rotation uses a pinned, recovery-root-authorized record binding the previous head, key identities and checkpoint. Planned rotation requires the old and new witness signatures; emergency rotation requires the independent recovery root and new key. Retired keys cannot be reused. Disable witness access during the offline ceremony, verify the current checkpoint, then independently update witness and client pins before restoring access. Historical backup anchors may be checked against independently validated witness epochs; restore still requires a fresh anchor signed by the current witness. A lost recovery root remains an operational gate.

Local real-signature, restart, replay, corruption and capacity fixtures passed. Independent host custody and an actual off-host restore remain unverified. The scoped compactvision drill passed. Independently provisioned witness and backup custody remain necessary for the production gate. Do not treat local process isolation as host separation. No production deployment or restart was performed. Evidence /tmp/tunnel-l7-system-acceptance.xDV3NpYs/FINAL-SHA256SUMS. Production NO-GO.

L7 verification: 12 focused tests, 222 Python tests, Go race and full non-cached regression passed. System CPU quota and bounded ext4 remount passed. Kernel user quota and off-host recovery remain blocked. Evidence /tmp/tunnel-l7-system-acceptance.xDV3NpYs/FINAL-SHA256SUMS. Production NO-GO.

### L7 compactvision off-host drill

The isolated SSH drill authenticated the configured host key and checked distinct machine-ID hashes. It generated the witness keys on the remote host, transmitted a verified backup bundle, rotated the remote witness with the independent recovery signature, and restored using a fresh current anchor while validating the historical anchor. The local authority rejected a stale database and the witness rejected a replay. Public proof and staged source hashes are in /tmp/tunnel-l7-offhost-acceptance.W9WkxDzK/offhost-report.json. Remote temporary files were removed after the drill.

The test used one remote SSH account for staging and witness execution. It does not establish independently administered production key custody or a protected service UID. Those gates require a restricted witness identity and separately held anchor. The kernel user-quota mount remains blocked on the tested host. Production NO-GO.

The compactvision drill used its system Python 3.8 and cryptography Ed25519 backend because its OpenSSL 1.1.1 lacks the production signer's command options. The staged provenance module postponed annotations for Python 3.8. These adaptations are recorded in the worker and staged-source digests. Production service compatibility on that host remains unverified.

### L7 Independent Witness Custody — scoped acceptance

On compactvision a transient systemd DynamicUser witness denied client UID access to its private Ed25519 key and anchor. A separate loopback sshd enforced a forced command and returned a verified signature. Temporary units, keys and SSH daemon were removed. Prior off-host rotation and restore evidence remains valid for its scoped test. The remote ext4 quota mount failed with ESRCH and quota_v2 is unavailable. The UID drill does not establish full production custody or rotation under that UID. L7 OPEN; Production NO-GO. Evidence /tmp/tunnel-l7-custody.ll6hIABz/FINAL-SHA256SUMS.

### L7 Integrated Witness Acceptance — OPEN

Existing isolated UID and off-host rotation evidence is retained. The combined restricted-UID rotation and restore transaction remains unverified. compactvision reports quota_v2 missing; the matching linux-modules-extra-5.15.0-1083-gcp package is available in the configured package index. No package or kernel change was made. Python 3.8/OpenSSL 1.1.1 require a test adapter; production service compatibility remains open.

The overflow stress fixture now allocates its large input before starting the existing five-second deadline. This removes allocation from the timed section. See the recorded failed experiment and subsequent Race ×3 and full regression results. Evidence /tmp/tunnel-l7-integrated.w25iJJUt/FINAL-SHA256SUMS. Production NO-GO.

### L7 Integrated Witness Acceptance — scoped results

The compactvision drill passed rotation, historical anchor verification and off-host restore under the separate nobody UID. Client key read and trust-file write attempts were denied. The transport used SSH plus sudo; forced-command SSH was verified separately in the earlier transient drill. Production restricted-SSH integration remains open.

The production signer now uses OpenSSL EVP Ed25519 via libcrypto, tested on Python 3.8/OpenSSL 1.1.1 and the local runtime. The matching linux-modules-extra-5.15.0-1083-gcp package contains quota_v2.ko and quota_tree.ko. Archive size 61,332,188 bytes, installed size 411,407 KiB. APT simulation proposes one new package and no removals. No module was installed or loaded. EDQUOT remains unverified pending authorization.

Evidence /tmp/tunnel-l7-integrated.w25iJJUt/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 Isolated Persistent Quota — scoped acceptance

On compactvision, the authorized linux-modules-extra-5.15.0-1083-gcp installation completed. Kernel 5.15.0-1083-gcp remained unchanged; quota_v2 and quota_tree were loaded. A private mount namespace and disposable ext4 loop image produced kernel EDQUOT for a non-root UID. The quota limit and usage survived unmount/remount. Unlink released the usage and a subsequent fsync write succeeded. The fixture unmounted and removed its temporary image. Earlier failed attempts are retained in the evidence directory.

Evidence /tmp/tunnel-l7-edquot.cJLANTlH/FINAL-SHA256SUMS. This scoped result does not close the remaining independent witness custody, restricted SSH, or disaster recovery Production Gates. L7 OPEN; Production NO-GO.

### L7 Witness generation commit and acceptance

Witness rotation stages a signed trust record and its private key in a private generation directory. A durable pending record precedes atomic replacement of the active pointer. Recovery validates the signed extension and checkpoint, completes the pointer switch, retires the old private key and removes the journal. Requests and rotation share a witness lease. The root-protected head pin must be an ancestor of the selected signed record. Independent custody of the latest anchor remains necessary to detect rollback of the entire local store.

The isolated compactvision drill used a separate UID, a loopback sshd with ForceCommand and pinned host keys, and the production SSH transport and witness entry point. It verified cross-UID denial, signed transitions, replay rejection, rotation and recovery after a real process exit. This is an isolated acceptance result. Production provisioning, independently administered latest-anchor custody and final off-host operational recovery remain open. Earlier off-host and quota evidence is retained with its original scope. Production NO-GO.

### L7 Operational disaster recovery contract

The restricted recovery endpoint accepts only recovery-root-signed store, restore and fetch requests. It uses fixed storage paths, bounded messages and a durable nonce ledger. Restore requires the root-custodied latest signed witness anchor and rejects stale backups. An independent custodian can authorize emergency witness rotation after key loss. The isolated drill reissued SSH credentials and recovered encrypted writer and receipt keys from the remote custodian before admitting the new primary.

The two-host drill used separate witness UID and root custody on compactvision, with the production forced-command entry points. It simulated primary loss by removing the isolated primary directory. Root custody, administrative separation and physical host replacement in production remain operational requirements. The test custodian is transient and uses privileged access. Production NO-GO.

### L7 Final Production Gate contracts

Anchor updates require a root-owned directory, an expected previous frame digest, a valid witness signature and a database matching the live checkpoint. The previous independently pinned anchor is a minimum. The caller holds the witness lease; the update uses a separate root-owned lock, fsync and atomic replacement.

SSH custody publishes restricted authorized_keys and its retired-key tombstones in one atomic file. Reusing a retired key or changing a fixed command binding fails closed. Key removal applies to new SSH authentication; operators must separately drain existing sessions. Revocation history has a bounded capacity and requires an independently reviewed migration when full.

The isolated two-host drill verified cross-UID denial, stale CAS rejection, revoked SSH login and reintroduction rejection, and a fresh exec takeover from a restored database. It used a privileged test custodian. A physical host replacement, independent production administration and retention policy remain open.

| Gate | Result | Remaining requirement | Evidence scope |
| --- | --- | --- | --- |
| Artifact / config / rollback authority | Scoped PASS | L6.3–L6.5 evidence remains scoped; L6.3, L6.4 and L6.5 OPEN | final-gates, activation, authority |
| Build containment / fault recovery | Scoped PASS / DEFERRED | L6.2d.5d remains DEFERRED; L6.2d OPEN | prior project L6.2d evidence |
| CPU quota | Scoped PASS | Verify effective limits on production host | system-acceptance |
| Memory / PID / OOM | Scoped PASS | Verify production cgroup policy and capacity | system-acceptance, closure |
| Filesystem ENOSPC / reserve | Scoped PASS | Provision dedicated bounded production filesystem | closure, system-acceptance |
| Persistent EDQUOT | Scoped PASS | Provision and verify production quota on its actual filesystem | edquot |
| Protected deployment / service identity | Scoped PASS | Independent production administrators must provision pinned read-only code and service policy | resource, readiness, final-gates |
| Authority transport / replay / CAS | Scoped PASS | Production access policy and operational monitoring remain open | final-gates, operational-dr |
| Witness UID / SSH restriction | Scoped PASS | Independent production identity and SSH policy not provisioned | final-gates, operational-dr |
| SSH key revocation | Scoped PASS | New logins and retired-key reintroduction rejected; existing sessions require separate draining | current gate review |
| Root / latest Anchor custody | Scoped PASS | Root-only durable CAS and rollback checks exercised; independent production administration and external recovery custody remain open | current gate review |
| Key rotation / crash recovery | Scoped PASS | Production key ceremonies and recovery ownership remain open | final-gates, operational-dr |
| Off-host backup / restore / takeover | Scoped PASS | Fresh process took over isolated replacement state; physical host replacement and operational drill remain open | current gate review |
| Backup retention / total host loss | OPEN | Require independently retained off-host copies and tested replacement infrastructure | operational-dr |
| Regression / Race / integrity | Scoped PASS | Python and new drill current; Go non-cached and Race reused from verified prior evidence | current gate review, final-gates |
| Production deployment approval | NO-GO | No production deployment, restart or operational sign-off authorized | current gate review |

Production NO-GO.


### L6–L7 final consolidation boundary

The consolidation distinguishes code defects, isolated acceptance gaps and operational prerequisites. No new code defect was established in this review. The real offline build still encounters ENOSPC within the 256 MiB hard workspace. L6.2d.5d stays DEFERRED and L6.2d / L6.2e stay OPEN. Scoped config, artifact, authority and rollback evidence is retained for L6.3–L6.5 and L7.

Production requires independently administered trust roots and latest anchors, protected deployment and restricted SSH with session draining on revocation, independently retained backups, actual replacement-host recovery, and host-specific resource enforcement. Isolated drills do not authorize production. Production NO-GO. See /tmp/tunnel-l6-l7-consolidation.latest for the matrix and checksum review.

### L6.2d.5d Bounded Build Scratch Storage — feasibility only

An isolated offline Linux ARM64 Go build passed with separate 768 MiB scratch and 256 MiB work tmpfs mounts. Sampled peak usage was 680184 KiB scratch and 31272 KiB work. This measures cache and temporary files together. It does not establish a disk quota or production mount contract.

The host has mkfs.ext4 and fusermount3 but no fuse2fs executable. A loop-backed filesystem requires privileges unavailable to the current unprivileged workflow. A disk-backed implementation needs an independently enforced capacity, mount audit and lifecycle integration before admission. Do not substitute an unbounded directory or silently enlarge HardWorkspace.

L6.2d.5d remains DEFERRED. L6.2d remains OPEN. Production NO-GO. No L7 expansion. Evidence: /tmp/tunnel-l625d-measure.latest.

### L6.2d.5d Disk-backed Scratch — integration candidate

The ext4 loopback mount probe passed. Added a candidate global scratch reservation and generation/quarantine unit fixtures. Python regression passed. The candidate is not yet connected to BuildExecutor or the mount auditor. Real disk-backed ENOSPC, cancellation, crash, unmount failure and full offline build acceptance remain outstanding.

Retain 768 MiB scratch, 256 MiB HardWorkspace and 480 MiB sealed input budget. L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO.

### L6.2d.5d disk scratch integration candidate

BuildExecutor accepts an opt-in trusted scratch provider and reserves scratch capacity through cleanup. The candidate mount auditor recognizes a separate bounded ext4 mount. The default build contract remains unchanged.

Python and Go regressions passed. The privileged provider, actual disk-backed full offline build, and ENOSPC, cancellation, crash and unmount-failure integration fixtures remain unverified. The mount probe alone does not establish these contracts. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d Final Integration — partial

BuildExecutor retains the scratch handle before provisioning, quarantines capacity while process cleanup is pending, and retries cleanup through the pending list. Python regression passed. Full Go race failed in TestMultiplexedReadCloseAndResponseLimit with context deadline exceeded. Focused race x3 passed. A trusted privileged disk provider and real disk-backed fault/build acceptance remain outstanding. Noninteractive sudo requires a password in this environment.

L6.2d.5d remains DEFERRED. Production NO-GO.

### L6.2d.5d provider lifecycle candidate

Added the owned scratch handle lifecycle and mount identity verification hook. The privileged backend and real disk-backed build/fault acceptance remain outstanding. Sequential Python, Go and Go race regressions passed. Evidence: /tmp/tunnel-l625d-provider.latest. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d privileged backend candidate

Private-namespace ext4 loop allocation, identity verification, ENOSPC and write recovery, unmount and disposal passed in the root-only live fixture. Full disk-backed BuildExecutor execution and crash, cancellation, unmount-failure and generation integration remain unverified. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d physical allocation candidate

The privileged backend now preallocates the image and detaches through the verified loop descriptor. The isolated live ENOSPC and cleanup fixture passed. Full nonprivileged disk-backed BuildExecutor integration and crash/cancellation/unmount failure fixtures remain open. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d descriptor transport candidate

A bounded Unix sequenced-packet descriptor transfer verifies peer UID and generation and rejects truncated or invalid responses. Unit test passed. It is not integrated with the privileged supervisor or BuildExecutor. Cleanup confirmation, mount namespace handoff, disk-backed offline build and fault acceptance remain open. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d Final Integration — local acceptance

The privileged scratch supervisor owns the 768 MiB ext4 image and loop device.
A permanently unprivileged worker receives only a directory descriptor over
SCM_RIGHTS. The supervisor and worker share the mount before the worker enters
its private user/mount namespace. The worker transfers cleanup ownership before
exiting. The supervisor confirms unmount and loop detachment before clearing
the global generation lock. A nonempty lock marker blocks new admissions after
an unexpected supervisor exit and requires verified recovery.

The actual offline Linux ARM64 runtime build passed with Go -p=1, a 256 MiB
workspace and 480 MiB sealed-input budget. Runtime SHA-256
d1b17e789219d041aafa8236a42fe0b3183b83f10f787717c2e98ef8e8e0d5d0.
SIGTERM and SIGKILL worker drills passed busy-unmount quarantine, generation
fencing and verified cleanup. Python 236/236, Go 64 packages and Go Race
64 packages passed sequentially. The first Python run lacked L7 fixture
environment variables and is retained alongside the successful run.

Evidence: /tmp/tunnel-l625d-final.DEL1l5zz. The build supervisor snapshot and fault snapshot are
archived separately. The local fixture transfers cleanup ownership to the
supervisor; automatic recovery of a killed privileged supervisor remains
unverified. Production remains NO-GO. No commit, push or service restart.

Final source-matched disk build rerun passed with the archived supervisor snapshot and the same runtime SHA-256.

### L6.2d.5d Supervisor Crash Recovery — local acceptance

The root-owned generation journal is held under an exclusive flock. Privileged
mount subprocesses inherit the lock, preventing recovery from racing provisioning.
A fresh privileged recovery process verifies the protected generation directory
and loop backing device/inode. A pinned loop remains quarantined. Cleanup clears
the journal only after the backing association and image are gone.

Actual supervisor SIGKILL and fresh-process recovery passed. A surviving worker
blocked recovery until its termination; verified detach then permitted the next
generation. The journal lives under /run and covers process restart. Malformed
or legacy journals fail closed and require operator review. Recovery must run
as root from a reviewed, root-owned snapshot in a private mount namespace.

Python 236/236 and full Go passed. The standard full Race run intermittently
hit existing five-second deadlines in two 16 MiB MCP tests. Full Race passed
with package parallelism -p=1, 64 packages, without timeout changes or skips.
Failure logs are retained. Evidence: /tmp/tunnel-l625d-crash-final.m9ruXHc1.
Production remains NO-GO. No commit, push or service restart.

Final acceptance also exercised automatic supervisor startup reconciliation.
A Race run exposed a child-wait notification timing window. The stdio transport
now closes a broadcast completion channel after process wait, so every waiter
observes completion. The targeted Fx lifecycle Race test passed three runs.
Final sequential Python, Go and serial-package Go Race passed. Prior failed
Race attempts remain in the evidence directory. Production remains NO-GO.


### L6.2d.5d Final Acceptance — local closure

Local acceptance passed. Python 236 tests, full Go, and full Go Race
(`-p=1`) ran sequentially with existing deadlines and no added skips.
The real disk-backed offline Go build passed. Runtime SHA-256
`7ff79144d6ec2726293bbc1c930b7cdcfc41542a71c60ddade2395d3ebbdc643`.

Security review covered supervisor SIGKILL recovery, generation journal and
exclusive lock ownership, SCM_RIGHTS transport, pinned-resource quarantine,
verified loop backing identity and capacity reservations. The journal is under
/run and covers process crashes within the host boot. Malformed or ambiguous
ownership fails closed. The 768 MiB scratch charge covers the 480 MiB sealed
input and 256 MiB workspace budgets with remaining filesystem overhead.
The supervisor snapshot is verified before root execution. Cleanup left no
generation directory and the retained budget lock is empty.

Evidence: /tmp/tunnel-l625d-releasecheck.7kIjINcS (SHA256SUMS).
Successful and failed attempts are retained, including prior crash fixtures
and regression environment failures. Production remains NO-GO. No commit,
push or production service restart was performed.


### L6.2 Integrated Final Review — 2026-12-22

L6.2d.5d disk-backed build and supervisor crash recovery are locally
accepted. Existing sequential Python 236, Go 64 and Go Race 64 results and
SHA-256 evidence were verified. No tests or builds were repeated for this review.

L6.2e remains OPEN. The accepted disk fixture calls BuildExecutor without
a provenance record or HEAD. The next integration must bind the admitted
source, selected dependency closure, toolchain and effective build settings
to the actual build, and verify linked version, binary metadata and digest.
A dirty local inventory cannot serve as release-approved source.

L6.3 effective-config and L6.4 artifact/archive/SBOM scoped fixtures passed.
Their existing evidence uses separately pinned artifacts. Bind the newly
built binary and approved records through the config and artifact verifiers
before closing the parent gates. L6.5c reference lifecycle is locally closed.
Parent authority acceptance still requires independently trusted keys,
fresh checkpoints and anti-rollback custody. L7 isolated drills remain
scoped; production provisioning and host replacement remain external gates.

Review evidence: /tmp/tunnel-l62-review.PbpaT0yU (SHA256SUMS).
Production NO-GO. No commit, push or production restart.


### L6.2e Final Build Provenance Acceptance — in progress

Implemented local sealed-view, source/HEAD, selected dependency, toolchain
and effective-environment binding. Disk builds now require a pinned final
authorization and verify the linked version, binary metadata and output
digest before returning evidence. Added negative pin, source, generation
and output boundary fixtures.

Six focused tests passed. Offline preflight resolved 521 packages and
66 modules. The local chain and output verifier passed against historical
artifacts. The initial module preflight required ZIPs absent from the
sealed cache; extracted module and go.mod hashes are verified against
go.sum without adding duplicate ZIPs to the capacity budget.

Actual privileged disk acceptance remains pending Primary Session sudo
authentication. Python, Go and Go Race full regressions have not started.
Evidence: /tmp/tunnel-l62e-evidence.qfFYs5xj. Production NO-GO. No commit, push or service restart.


### L6.2e Final Build Provenance Acceptance — local closure

Linux ARM64 runtime disk-backed offline build passed with mandatory sealed
source/HEAD, selected dependency closure, toolchain view, effective Go
environment and pinned provenance receipt. The output transaction verified
linked version, binary metadata and SHA-256 before returning evidence.
The local source inventory is dirty and is not release-approved.

Runtime SHA-256:
`0b163d7f6c13ade7170603cd31a9a4a14ddddbc0cc432b49f54a36f8afe0708b`

The same runtime passed the L6.3 signed effective-config binding, L6.4
archive/SBOM identity and L6.5 guarded local authority and replay rejection
fixtures. The fixture keys and minimal SPDX seed are local test material.
Production signing, exhaustive release SBOM and independently operated
authority remain separate gates.

Six new negative tests passed. Python 242 passed, followed by Go and Go Race
(`-p=1`); the uncached Go runs each passed 64 packages. No test deadlines or
skips were added. Earlier preflight failure and cached results are retained.
The generation directory was removed and the retained budget lock is empty.

Evidence: /tmp/tunnel-l62e-final.N01ImLAR (SHA256SUMS).
Production NO-GO. No commit, push or production service restart.

### L6 Integrated Final Review — 2026-12-22

Local review complete. Production remains NO-GO. This review inspected
existing contracts and verified evidence hashes without rerunning tests.

| Stage | Local evidence | Remaining boundary |
|---|---|---|
| L6.1 | Canonical Git-visible inventory, HEAD/index/raw-byte checks and clean release policy | Latest build uses a dirty non-release inventory; obtain a clean independently approved source snapshot for release. |
| L6.2a–c | Native three-flavor metadata/version checks, selected Go dependency integrity and offline Admin UI generation | Latest sealed build covers Linux ARM64 runtime only. Extend the release matrix to other intended flavors/platforms, including generated UI and companion inputs where applicable. |
| L6.2d–e | Sealed source/toolchain/module views, selected closure, offline environment, bounded disk scratch, privileged supervisor crash recovery and pinned build receipt; output version, metadata and digest verified | Production must independently approve source/view/receipt pins and deployment policy. Local fixture issuance is not release authorization. |
| L6.3 | Effective configuration precedence, consumer authority, canonical redacted export and signed binary/build binding; same new runtime bound by local fixture signer | New chain signs a fixture configuration in a helper. Verify the actual release executable's approved profile/export and independent signer policy; redaction intentionally excludes secrets. |
| L6.4 | Binary, archive inventory, embedded/downloadable SPDX and license evidence identity; same runtime archive verified | Minimal SPDX seed and fixture keys do not establish exhaustive dependency SBOM. Generate and review the real release SBOM and companion evidence for applicable flavors. |
| L6.5 | Pinned verifier, signed grants, replay rejection, guarded local checkpoint CAS, receipts, rotation and recovery reference fixtures | Latest chain uses local SQLite and test keys. Independently operate authority, latest checkpoint/receipt custody, key rotation, retention and capacity policy; test rollback resistance across separate trust domains. |

The new Linux ARM64 runtime has SHA-256
`0b163d7f6c13ade7170603cd31a9a4a14ddddbc0cc432b49f54a36f8afe0708b`.
Its sealed closure records 521 packages and 66 selected external modules.
The source snapshot is dirty and release=false. The build is bound to the
recorded HEAD plus the snapshot bytes, so HEAD alone does not identify it.
The local receipt binds source, views, build, binary and archive evidence.
The fixture challenge and keys are local test material.

The prior final run recorded 242 Python tests and 64 Go and 64 Go Race
packages with uncached Go execution. No new tests were run in this review.
Evidence: /tmp/tunnel-l62e-final.N01ImLAR, SHA256SUMS
`16be32cc718235f5a035f46a97604cdb71187b2c843b550a1fbef252a41ef648`.

Follow-up order

1. Define the release flavor/platform matrix and clean source approval policy.
   Stage and pin each required toolchain, dependency, UI and companion input.
2. Extend the sealed offline acceptance to that matrix; verify actual
   executable config exports and produce complete release SBOM/license evidence.
3. With separate authorization, provision independent signing, external
   authority and checkpoint custody. Verify freshness, recovery, rotation,
   revocation, retention and resource policy under that trust boundary.
4. Reuse L7 isolated recovery evidence. Production administrators must verify
   protected deployment, restricted transport, backup/anchor custody and
   host replacement. Coordinate hosted/upstream/platform gates with M5.8.
5. Review the collected evidence for Production Readiness. Release or
   deployment requires separate authorization. Production remains NO-GO.


### Release Build Matrix & Source Admission

The release matrix consists of six OS/architecture pairs and three flavors.
An independently supplied policy digest binds the clean Git inventory and
HEAD, workflow, Go toolchain view, effective build and dependency closure.
Full additionally binds the Admin UI asset inventory. Companion flavors bind
the cloudflared bytes, source manifest and provenance record. The disk
executor rechecks these inputs in the sealed views before building.
Verified output and companion bytes are packaged with a digest record after
the output verification transaction. Policy issuance is external to the
executor. The local fixture issuer has no production authority.

The existing disk backend supports native Linux ARM64. Other native targets,
independent policy custody and hosted release workflow integration require
further acceptance. Native Linux ARM64 runtime disk build passed using
clean HEAD 3768a3da30447a4f66972ac93b304f0ed1f909ea and a local fixture
policy. Binary SHA-256 is
`ade777e428d1a098cad5b3b65cb4f91b0dc9e117bef81459150f2aec680aadbe`.
This test does not approve the current dirty worktree or hosted release.
Production NO-GO.


### Release Offline Input Provisioning

Native Linux ARM64 UI and cloudflared candidates and both release flavors
passed local sealed disk acceptance. The full flavor places Go cache in
the bounded workspace and temporary files and output in scratch, then
reclaims the cache before copying the verified output into the workspace.
Resource limits remain unchanged. The runtime-cloudflared result predates
this shared output handling change and was retained without rebuilding.
Evidence and failed attempts are recorded under the provisioning path
identified by /tmp/tunnel-release-provision.latest. Local fixture policies
grant no production authority. Production NO-GO.

### Release Artifact Integration

The local adapter pins the complete disk input set, checks source, HEAD,
policy, admission, sealed views, output and companion metadata, and binds
the archive, SBOM and L6.3–L6.5 fixture records into a detached chain.
The SPDX inventory covers selected Go modules and the frozen Admin UI
lock, including optional and development inputs. Unverified license
conclusions remain NOASSERTION; the artifact license report is separate.

The final verifier additionally requires the actual binary's redacted
effective-config diagnostic to match the signed config record. The clean
HEAD used for the retained Linux ARM64 builds lacks this diagnostic.
The version-2 signed fixture chains are provisional and do not satisfy
the final gate. The working-tree L6.3 files cannot be represented as part
of that clean HEAD. Independently approved source and authority remain
required. Production NO-GO.

### Release Source Baseline Alignment — local acceptance

Atomic commit e84eeb7168753eba9822fb1a8b1103f73107da38 contains
the 232 approved files. Committed blob hashes match the approved manifest.
A separate clean checkout produced all three Linux ARM64 disk builds.
Actual effective-config diagnostics, archive and SPDX verification, release
policy and sealed-view binding, local L6.3–L6.5 signed chains and targeted
substitution rejection passed. Local fixture keys grant no production trust.

runtime SHA-256: 8a6b8879427ea2edda12b75ed0479337b57b60a84ba068202e2d2856a2fe14d3
runtime-cloudflared SHA-256: 12095581c131273fd675eeb9e0ea0c21bd26521b57d51054fdb7105c23e9f3c1
full SHA-256: cb8e40ec300bb8f30beb21df296db484d6f210c03c5f511e23688462a8a327f4

Evidence: /tmp/tunnel-release-aligned.latest (path pointer).
Initial checkout bytecode rejection and provisioning failures are retained.
The runner was separated from the clean checkout. Capacity limits remain
480 MiB sealed, 256 MiB workspace and 768 MiB scratch.
Cross-platform native acceptance and independent production authority remain
open. Documentation updates after acceptance are uncommitted.
No push or production service restart. Production NO-GO.

### Release matrix host and target contract

The disk backend runs on Linux amd64 or arm64. The Go toolchain must match
the host, while GOOS and GOARCH select one of the six release targets.
Each flavor binds its own source, closure, auxiliary inputs and policy pins.
UI tools execute on the host. Cloudflared is built for the target.

Executable format and machine checks supplement Go metadata checks.
Cross builds produce metadata-only candidate evidence, with no executed
version output. The v3 native-only gate rejects cross candidates. Release
Chain v4 accepts separately collected native execution evidence on a matching
Linux host while retaining the original build mode.
The existing ARM64 record format remains readable, with its historical
host interpreted as Linux ARM64. Cross-platform native backends and
independent production authority remain pending.

### Linux AMD64 cross-build acceptance

The Linux ARM64 host produced all three Linux AMD64 flavors through the
bounded offline disk executor. ELF machine, Go metadata, dependency closure,
Cloudflared, archive and SPDX checks passed with local fixture pins. The
source was clean HEAD e84eeb7168753eba9822fb1a8b1103f73107da38;
the updated runner is separately inventoried and remains uncommitted.

Cross outputs have no executed version or effective-config proof. Native
acceptance must be performed on a matching host. Local fixture signatures
and pins do not establish production authority. Evidence is recorded at
/tmp/tunnel-amd64-cross.latest. Production NO-GO.

### Linux AMD64 native acceptance

The three Linux AMD64 cross-built artifacts were transferred to compactvision
and checked against the transfer manifest before native execution. Linked
version and effective config were checked for each flavor, and Cloudflared
version was checked for the companion flavors. The ARM64 host verified the
returned evidence and the local L6.3–L6.5 fixture chain. Cross-build origin
remains recorded as cross; native execution does not change that origin.

The temporary chain verifier permits only the recorded Linux host values
and retains the original signed build bytes. The adapter patch and failed
attempts are retained with the evidence at /tmp/tunnel-native-transfer.CTwyzT6q. The local fixture keys and
SSH transport do not establish independent production authority. Production
remains NO-GO.

### Native Acceptance Integration

The shared verifier accepts legacy build records and explicit Linux build
hosts. The native collector checks independently supplied transfer and input
pins, admits the target, and runs only sealed binaries on a matching Linux
host. Release Chain v4 binds the native attestation, version and diagnostic
outputs to the original build, artifact, archive and SBOM records. Its
verification path performs no target execution. Trusted receipt keys and
independent chain pins remain caller responsibilities.

The local fixture evidence does not establish production authority. Tests
and evidence are recorded at /tmp/tunnel-native-integration.SGQxuWFW. Production remains NO-GO.

### L6 conditional local closure

Linux ARM64 and AMD64 acceptance covers the three flavors using local fixture
authority. AMD64 build origin remains cross, with native execution evidence
collected separately. The v3 gate requires native build origin; v4 binds
separate native execution evidence and independently supplied pins and keys.
The collector uses Linux sealed memfd execution on a matching Linux host.

macOS and Windows build and native acceptance are deferred for both
architectures. Their native execution contracts require platform-specific
implementation and validation. No PASS is asserted for those targets.
Production authority and release gates remain open. Full regression passed
on the current working tree, which includes unrelated L7 changes. The
proposed L6 commit has not been tested in isolation. Evidence: /tmp/tunnel-l6-closure.qNgkbZKS.
Production NO-GO.

### L7 conditional local closure

The local authority, protected journal, bounded transport, witness rotation,
and off-host recovery contracts passed isolated acceptance. Deployment
inventory includes the complete local import closure and is checked using
isolated Python. The two-host drill used a privileged test custodian.

Independent production administration, physical host replacement, production
credential lifecycle and SSH session draining, protected resource policy and
independent backup retention remain deferred. Production remains NO-GO.

The local development sequence is L7 conditional closure, M5 local final
review, then M6 unsolicited execution notification integration. Hosted
acceptance and production authorization remain separate. Evidence: /tmp/tunnel-l7-closure.cyCU2GMt.

### M5 Local Final Closure

| Scope | Local contract and disposition |
| --- | --- |
| M5.1 | Exclusive STDIO reader ownership and bounded lifecycle logging; blocked sinks do not hold lifecycle locks. |
| M5.2 | Generation fencing and bounded identity history; production external cancellation fails closed without authenticated target incarnation. |
| M5.3 | Legacy negotiation remains DEFERRED pending an explicit compatibility decision. Existing initialization guards and fallback fixtures do not establish hosted negotiation. |
| M5.4 | Preserve completed responses across retirement; bound restored response and notification data. Explicit owner cancellation or Close releases handles. |
| M5.5 | Real Fx fixtures cover mode selection, initialization, concurrent routing, restart, cancellation/ACK, overload and shutdown on Linux ARM64. |
| M5.6 | Local accounting and stress acceptance covers retained payloads and ownership. Temporary allocation, SDK reclamation and total heap/RSS remain production policy concerns. |
| M5.7 | Strict local mock verifies command IDs, opaque shard routing, response/error preservation, oversized responses and ACK behavior. Hosted semantics remain unverified. |
| M5.8 | Review permits local experimental development. Serialized remains default; production opt-in and hosted dispatch remain NO-GO. |

The current Go tree matches HEAD. The uncached Go and Go Race regressions
recorded with L7 cover this tree, including the M5 packages and E2E tests.
Earlier specialist evidence applies to its recorded source revisions; it
was not rerun for this review. Evidence: /tmp/tunnel-m5-local-final.YbiAcP21.

Hosted Control Plane, upstream compatibility, macOS/Windows native process
lifecycle and production gates remain deferred. Release provenance and L7
local recovery acceptance do not establish independent production trust.
M6 local receiver coordination may follow; hosted notification dispatch
requires separate acceptance. Production NO-GO.

### M6.a Local receiver contract

The experimental transport may be given an ExecutionReceiver and a captured
physical generation. Trusted local code binds an execution ID to a conversation
before accepting a notification. The `notifications/terminal-toolkit/execution`
params contain exactly conversation, execution, generation and terminal status
(completed, failed or cancelled). Unknown and duplicate fields are rejected.
IDs are printable ASCII, at most 128 bytes; the encoded params limit is
1024 bytes. The receiver has 256 generation-scoped binding slots and 64
queued notices. Released IDs retain a tombstone until generation advance to
prevent delayed events from reaching a reused identity.

A full queue rejects the event without marking it delivered. Disconnect
fences the captured generation and clears queued notices. Advancing requires
a strictly newer generation. Consumers must recheck local ownership before
acting. The receiver does not authenticate a hostile child; trusted local
binding and transport ownership remain prerequisites. No hosted dispatch,
automatic replay or conversation wake-up is enabled.

### M6.b Local publisher contract

Terminal Toolkit creates a binding only through a trusted local adapter,
with a conversation identity and a physical-connection generation. The
execution manager supplies its generated execution ID. Ordinary tool calls
have no binding and emit no execution notices. A detached execution emits
at most one completed, failed or cancelled notice after collectors and
output file closure settle. Late detachment after completion is supported.

Each physical connection owns one publisher. The queue holds at most 64
notices including the active send. A send failure or overflow drops the
notice; getExecution remains the recovery path. Closing the connection
discards queued notices without waiting for a blocked sink. In-flight
notices retain their original generation and cannot be accepted by a
replacement receiver. The caller must establish trusted bindings on both
sides and advance the receiver before using a replacement connection.

A real Node child fixture exchanged framed notifications with the Go
receiver probe. The SDK adapter was tested with a server double; a live
SDK session and installed TypeScript build remain pending. M6.c covers
reconnection and polling recovery. Production NO-GO.

### M6.c Local recovery contract

LocalExecutionTracker binds a conversation and execution to a trusted polling
callback for one physical generation. It reconciles terminal notifications and
explicit polling under one resolution lock. Polling occurs outside the lock;
a result is rejected after release, generation change or shutdown. At most
one poll per binding may be in flight. A full receiver queue leaves polling
available. A disconnected generation may poll its original endpoint while
that endpoint remains reachable. Advancing clears bindings and never
automatically rebinds or replays work.

The local session fixture uses a real Go MCP SDK client and a Node JSON-RPC
wire server running ExecutionManager. It does not establish a live TypeScript
SDK server session. TypeScript build and SDK server acceptance remain pending
until the pinned dependencies are available. Hosted dispatch stays disabled.

### M6 Local Final Review

Router-delivered notices reserve their encoded parameter size against the
existing shared multiplexer payload budget. A queued lease is released on
pop, binding release, disconnect or generation advance. Standalone receivers
use their own bounded budget. Fixed binding metadata remains separately
count-bounded. These are accounted payload limits, not a process RSS limit.
Router completion is signalled only after receiver generation fencing.

Local Go and Go Race regression, receiver budget fixtures and the Go SDK /
Node wire session passed. The TypeScript SDK build and live server session
remain deferred. The local adapter is opt-in and requires trusted binding
handoff. Hosted dispatch is disabled. Production NO-GO.

## P12.1 repeated initialization

For a ready generation, repeated initialize requires matching owner values, including when both are absent. A known owner and an absent or different owner remain distinct. Physical initialization comparison excludes logical clientInfo and capabilities, and the per-request terminal-toolkit/responseDeadline hint. Protocol version and other metadata remain compared. The cached response reflects the original physical handshake; the child does not renegotiate client capabilities for later callers. Server-initiated calls remain unsupported. Changed inputs are normalized only up to 64 KiB each; this is a transient input bound, not a heap/RSS guarantee. Conflicts use initialize_conflict diagnostic classification. Mock Control Plane/Fx/STDIO numeric ID 0 regression passed; actual hosted owner and reconnect behavior remain unverified. Production NO-GO.

P12.1 local full Go and race regressions passed (exit 0). Linux ARM64 candidate 0.0.24-preview.2 was built from uncommitted source for isolated hosted acceptance. Production remains NO-GO.

P12.1 follow-up: the hosted Codex and OpenAI MCP clients supplied different clientInfo and capabilities without session IDs. Equivalent physical protocol initialization now reuses the existing result for matching owners, including two absent owners. Scoped Go Race and Fx/STDIO regression passed. Hosted repeated initialization and subsequent calls passed on 8b46758.


## P12 Preview hosted non-blocking acceptance

The running Linux ARM64 client reported 8b46758 and the profile selected multiplexed. Concurrent connector calls with 5s and 6s long operations completed long-first. In the 6s trace, the short outbound request appeared about 1.98s after the long inbound response. The observed scheduling boundary is before the outbound trace; these measurements cannot distinguish Control Plane, connector scheduling or earlier Tunnel queueing. No Router defect was established.

Background execution returned an ID, getExecution reported running, and cancellation subsequently reported cancelled. Later MCP calls succeeded. Local Dispatcher reverse-completion and Real Fx/STDIO routing, active cancellation, preservation and cancellation ACK tests passed. The hosted cross-request non-blocking criterion remains open. Verify with independent hosted callers and overlapping Tunnel arrivals before changing the transport. Production NO-GO.

Sanitized traces and local test output are recorded in [P12 Preview evidence](evidence/p12-preview/SHA256SUMS). No production configuration or service was changed for this acceptance.

## P12.3 integration evidence

A short request completed between the outbound and inbound trace events of
the 90-second request. The available session and window metadata matched,
so distinct conversation ownership cannot be established from these logs.
Background execution completed with exit 0; foreground 10-second requests
returned normally. See [sanitized evidence](evidence/p12-3/SHA256SUMS).
The isolated staging procedure is documented in
[Preview readiness](preview-release-readiness.md). Production remains NO-GO.

## P12.4 clean artifact acceptance

Clean Preview build and provenance checks passed for Tunnel beed5fdeb896c97df180ee9edb9b7299816edd1d and Toolkit 0631ca025842216dc4449a57ae179b0a5b7d2d29. Isolated version selection and rollback passed; no hosted service was restarted. The Tunnel check covered executable version reporting. See [evidence](evidence/p12-4/SHA256SUMS). Production NO-GO.
