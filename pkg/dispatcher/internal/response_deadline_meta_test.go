package dispatcherinternal

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

func TestForwardResponseDeadlinePreservesMeta(t *testing.T) {
	polled := time.Now()
	req := &jsonrpc.Request{Method: "tools/call", Params: json.RawMessage(`{"name":"shell","_meta":{"openai/subject":"opaque"}}`)}
	out := forwardResponseDeadline(req, polled.Add(30*time.Second), polled)
	if out == req {
		t.Fatal("expected copy")
	}
	var params struct {
		Meta map[string]json.RawMessage `json:"_meta"`
	}
	if err := json.Unmarshal(out.Params, &params); err != nil {
		t.Fatal(err)
	}
	if string(params.Meta["openai/subject"]) != `"opaque"` {
		t.Fatal("lost original metadata")
	}
	var hint struct {
		TimeoutMs   int64 `json:"timeoutMs"`
		RemainingMs int64 `json:"remainingMs"`
	}
	if err := json.Unmarshal(params.Meta[responseDeadlineMetaKey], &hint); err != nil {
		t.Fatal(err)
	}
	if hint.TimeoutMs != 30000 || hint.RemainingMs < 0 || hint.RemainingMs > 30000 {
		t.Fatalf("invalid hint: %+v", hint)
	}
	if string(req.Params) != `{"name":"shell","_meta":{"openai/subject":"opaque"}}` {
		t.Fatal("mutated original")
	}
}
func TestForwardStdioForwardingModePreservesDeadlineAndOverridesReservedKey(t *testing.T) {
	original := `{"name":"systemInfo","_meta":{"terminal-toolkit/stdioForwardingMode":"caller","terminal-toolkit/responseDeadline":{"timeoutMs":1000},"custom":"retained"}}`
	req := &jsonrpc.Request{Method: "tools/call", Params: json.RawMessage(original)}
	for _, mode := range []string{"serialized", "multiplexed", ""} {
		out := forwardStdioForwardingMode(req, mode)
		if out == req || string(req.Params) != original {
			t.Fatal("expected copy without mutation")
		}
		var params struct {
			Meta map[string]json.RawMessage `json:"_meta"`
		}
		if err := json.Unmarshal(out.Params, &params); err != nil {
			t.Fatal(err)
		}
		if string(params.Meta["custom"]) != `"retained"` || string(params.Meta[responseDeadlineMetaKey]) != `{"timeoutMs":1000}` {
			t.Fatal("lost or changed unrelated metadata")
		}
		got, exists := params.Meta[stdioForwardingModeMetaKey]
		if mode == "" {
			if exists {
				t.Fatal("non-stdio forwarded caller mode")
			}
		} else if string(got) != `"`+mode+`"` {
			t.Fatalf("unexpected mode: %s", got)
		}
	}
}

func TestForwardStdioForwardingModePreservesAmbiguousMetadata(t *testing.T) {
	for _, raw := range []string{`{"_meta":null}`, `{"_meta":{"x":1,"x":2}}`, `{"_meta":{},"_meta":{}}`} {
		req := &jsonrpc.Request{Method: "tools/call", Params: json.RawMessage(raw)}
		if forwardStdioForwardingMode(req, "serialized") != req {
			t.Fatalf("rewrote ambiguous metadata: %s", raw)
		}
	}
}

func TestForwardResponseDeadlineSkipsInvalidParams(t *testing.T) {
	req := &jsonrpc.Request{Params: json.RawMessage(`{"_meta":null}`)}
	if forwardResponseDeadline(req, time.Now().Add(time.Second), time.Now()) != req {
		t.Fatal("must preserve invalid metadata")
	}
}
