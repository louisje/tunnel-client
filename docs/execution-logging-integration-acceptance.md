# EN-4 Integration acceptance

Windows AMD64 personal-use scope. Baselines: Toolkit main 4c5231a,
Tunnel Client master 549c6ee. Existing local Toolkit dist entry is used
read-only with an isolated home; no installed service is replaced.
Go test binaries are isolated candidates, not a public release.

Opt-in TestRealToolkitExecutionLogging uses actual serialized stdio
transport and Toolkit child. Foreground output, background idle completion,
local logging, response isolation, cancellation, execution removal and
controlled child replacement passed (5.46s). Sensitive sentinel is absent
from lifecycle log. Replacement reinitializes and reuses request IDs.
Existing Fx harness systemInfo passed all four serialized/multiplexed
standard/codemode cases (5.01s). This is a mock control plane, not live cloud.
Full logging lifecycle is tested at the transport boundary, not through
the complete Fx harness. M6 and scoped race verification passed three repetitions (27.152s), execution 96f3625f-8538-4631-a6ea-7466ddb0c432, verified exit 0, empty stderr.

Run with absolute TERMINAL_TOOLKIT_NODE and TERMINAL_TOOLKIT_ENTRY
and go test -tags terminal_toolkit_integration ./pkg/mcpclient
-run '^TestRealToolkitExecutionLogging$'.

## Final evidence and decision

EN-0 source feasibility; EN-1 Toolkit publisher specialist 3, M6 6,
direct/proxy wire 2, build and native runner packaging verification;
EN-2 mcpclient/dispatcher and scoped race x3; EN-3 full mcpclient/dispatcher,
logging validation and negotiation, bounded sink and generation fixtures,
Windows native PID fixture repair and scoped race x3; EN-4 real Toolkit
transport and four Fx mode cases plus M6/reader/logging race x3.

GO for personal-use candidate on Windows AMD64 within tested scope.
No live deployment or public release qualification. Logging is best effort,
polling authoritative; no guarantee of delivery, old admitted records may
drain after replacement. Historical outer runner exit limitation remains.
The real transport fixture does not prove every lifecycle event through
the cloud control plane, nor every cancellation/retirement interleaving.
No formal service replacement or restart authorized.

Final resource audit: EN-4 execution exited normally; four EN-4 logs
removed after recording results. No matching EN-2/3/4 or EN-1 named
temporary paths remain in MSYS /tmp. Existing tracked Toolkit dist and
shared Go caches retained. Historical installed outer runner PIDs 32976
and 43072 remain visible; no termination authorized. Their completion
and associated runtime storage reclamation are not verified. This is
the previously accepted legacy runner limitation, not EN-4 test failure.
