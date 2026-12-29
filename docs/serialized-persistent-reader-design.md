# EN-2 Serialized persistent reader

The serialized stdio shared connection owns one reader per physical generation.
The reader starts on first shared Connect and uses a physical-lifetime context,
not a request context. Multiplexed and non-stdio paths are unchanged.
Existing serialized admission, initialization shim, deadline tombstones,
response aliases and response preservation remain above the mailbox.

Idle non-response frames are consumed and counted, not replayed to a future
request. EN-3 will add local logging consumption and negotiation; neither is
implemented here. Active frames and late responses retain FIFO ordering.
The mailbox is bounded to 64 frames and 32 MiB encoded bytes; overflow closes
the physical connection rather than silently dropping a response. The SDK
decodes a frame before this mailbox limit applies; this is not a wire-size cap.
Logical cancellation stops only the mailbox wait. Physical close cancels the
reader, and replacement creates a separate mailbox.

Acceptance: EN-2.0 baseline master fd87d9c, Toolkit main 9abb178;
EN-2.1–2.5 initial implementation and physical idle, single-reader, cancellation,
overflow and existing serialized regression fixtures. Final mcpclient and dispatcher regression passed (21.220s / 0.800s).
UCRT64 race specialist suite passed three repetitions (11.491s).
The initial MSYS gcc compilation failed because native Windows cgo requires
MinGW; the old installed runner temporarily retained its running status
without a verified exit code. PID 19604 was no longer visible at follow-up.
The first UCRT64 run exposed a fixture regression: generation metadata alone
does not imply real stdio ownership. Activation now requires the concrete
stdioGenerationConnection. No data race was reported in the passing run.

Limits: reader starts on first Connect, idle frames are counted and discarded,
and byte accounting applies after SDK decoding. Replacement isolation fixture
tests independent mailboxes; existing generation/retirement fixtures cover
the serialized wrapper. EN-3 negotiation and structured logging are excluded.

Closure scope: Windows AMD64 scoped regression only; no public release or
other-platform qualification. Original compiler failure and unverified old
runner exit are historical environment limitations. EN-3 remains planned.
