# EN-3 Local execution logging

Serialized physical reader observes logging capability in matching initialize
response, requests info level after initialized, and consumes the private
response and logging notifications locally. One attempt per physical reader,
random private ID, two-second bounded wait. No upstream forwarding.
Unsupported capability is skipped. Failed negotiation is best effort.
Only execution.statusChanged with validated UUID, status, severity, background,
timestamp and optional exit code is logged. Unknown fields are not retained.
16 KiB validation cap applies after SDK decoding. Generation is checked under
the child supervisor lock before admission to the existing 32-entry asynchronous
lifecycle logger; already admitted entries may drain after replacement and carry
their original generation. M6 and multiplexed mode remain unchanged.

Initial specialist race x3 passed. Full dispatcher passed; full mcpclient
failed Windows Job Owner descendant reaping. Isolated repeat also failed once
with Access is denied opening descendant PID. This fixture does not connect
a reader; the initial cause was investigated in the follow-up below.

Follow-up: Windows owner fixture used MSYS PID as native PID and opened
the handle after parent exit. Now reads /proc/child/winpid and holds a
native synchronization handle before releasing the parent. Isolated x3
passed (4.716s). Full mcpclient/dispatcher passed (19.379s/0.658s).
Actual JSON sink, stale generation rejection, sensitive field exclusion,
unsupported capability, rejection, timeout and late reply fixtures added.
Final scoped UCRT64 race x3 exited 0 (32.124s). Existing asynchronous logger saturation
fixtures remain applicable to the shared queue. Already admitted records
may drain after generation replacement. No EN-4 real Toolkit integration.

Closure scope: Windows AMD64 scoped verification, not public release or EN-4.
