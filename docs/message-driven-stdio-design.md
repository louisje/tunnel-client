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

Select multiplexed STDIO explicitly using YAML `mcp.stdio_forwarding_mode: multiplexed`, environment `MCP_STDIO_FORWARDING_MODE=multiplexed`, or CLI `--mcp.stdio-forwarding-mode=multiplexed`. Precedence: CLI, environment, YAML, default serialized. No automatic fallback. HTTP/SSE/Harpoon forwarding unchanged.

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
