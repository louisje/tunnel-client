package mcpclient

import (
	"encoding/json"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/stretchr/testify/require"
	"testing"
)

func TestStdioInitializeMode(t *testing.T) {
	for _, mode := range []string{"serialized", "multiplexed"} {
		original := &jsonrpc.Request{Method: "initialize", Params: json.RawMessage(`{"protocolVersion":"v","_meta":{"custom":42,"terminal-toolkit/responseDeadline":{"timeoutMs":5}}}`)}
		out := withStdioInitializeMode(original, mode).(*jsonrpc.Request)
		require.NotSame(t, original, out)
		var params struct {
			Meta map[string]json.RawMessage `json:"_meta"`
		}
		require.NoError(t, json.Unmarshal(out.Params, &params))
		require.JSONEq(t, `42`, string(params.Meta["custom"]))
		require.JSONEq(t, `{"timeoutMs":5}`, string(params.Meta["terminal-toolkit/responseDeadline"]))
		require.JSONEq(t, `"`+mode+`"`, string(params.Meta[stdioModeMetaKey]))
		require.NotContains(t, string(original.Params), stdioModeMetaKey)
		for _, method := range []string{"tools/call", "notifications/initialized", "tools/list"} {
			req := &jsonrpc.Request{Method: method, Params: original.Params}
			require.Same(t, req, withStdioInitializeMode(req, mode))
		}
	}
	for _, raw := range []string{`null`, `{"_meta":null}`, `{"_meta":{"x":1,"x":2}}`} {
		req := &jsonrpc.Request{Method: "initialize", Params: json.RawMessage(raw)}
		require.Same(t, req, withStdioInitializeMode(req, "serialized"))
	}
}
