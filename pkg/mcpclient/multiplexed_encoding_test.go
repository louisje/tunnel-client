package mcpclient

import (
	"encoding/json"
	"fmt"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/stretchr/testify/require"
	"strings"
	"testing"
)

func TestMultiplexedEncodingPreflight(t *testing.T) {
	for _, s := range []any{nil, float64(0), float64(-123), float64(9007199254740991), "", "plain", "<>&", "\x00\n\t\\\"", "\u2028\u2029", "\xff", "中文", strings.Repeat("\x00", 4096)} {
		id, e := jsonrpc.MakeID(s)
		require.NoError(t, e)
		for _, r := range []*jsonrpc.Response{
			{ID: id, Result: []byte(` { "x" : " a \\" , "y": [ 1, 2 ] } `)},
			{ID: id, Error: &jsonrpc.Error{Code: -32603, Message: "error", Data: []byte(` { "detail" : " a " } `)}},
		} {
			wire, e := jsonrpc.EncodeMessage(r)
			require.NoError(t, e)
			require.EqualValues(t, len(wire), multiplexedResponseSizeLowerBound(r, id), "id=%q wire=%s", s, wire)
			require.False(t, multiplexedResponseOversized(r, id, len(wire)))
			require.True(t, multiplexedResponseOversized(r, id, len(wire)-1))
			require.Zero(t, testing.AllocsPerRun(10, func() { _ = multiplexedResponseSizeLowerBound(r, id) }))
		}
	}
}
func BenchmarkMultiplexedEncodingPreflight(b *testing.B) {
	id, _ := jsonrpc.MakeID(strings.Repeat("\x00", 1<<20))
	r := &jsonrpc.Response{ID: id, Error: &jsonrpc.Error{Code: -1, Message: "error"}}
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		_ = multiplexedResponseSizeLowerBound(r, id)
	}
}

func TestMultiplexedEncodingPreflightErrors(t *testing.T) {
	id, _ := jsonrpc.MakeID("id")
	for _, msg := range []string{"", "<>&", "\x00\n\t\\\"", "\u2028\u2029", "\xff"} {
		e := &jsonrpc.Error{Code: -1, Message: msg, Data: []byte(` { "x": " a " } `)}
		for _, err := range []error{e, fmt.Errorf("wrapped: %w", e)} {
			r := &jsonrpc.Response{ID: id, Error: err}
			wire, err := jsonrpc.EncodeMessage(r)
			require.NoError(t, err)
			require.LessOrEqual(t, multiplexedResponseSizeLowerBound(r, id), int64(len(wire)))
			require.False(t, multiplexedResponseOversized(r, id, len(wire)))
			require.True(t, multiplexedResponseOversized(r, id, len(wire)-1))
		}
	}
	r := &jsonrpc.Response{ID: id, Result: []byte(strings.Repeat(" ", 4096) + "null")}
	wire, e := jsonrpc.EncodeMessage(r)
	require.NoError(t, e)
	require.False(t, multiplexedResponseOversized(r, id, len(wire)))
	require.True(t, multiplexedResponseOversized(r, id, len(wire)-1))
}

func TestMultiplexedEncodingRewriteBound(t *testing.T) {
	fields := map[string]json.RawMessage{"requestId": []byte(`"mux"`), "other": []byte(` [ 1, 2 ] `)}
	for _, s := range []string{"", "plain", "<>&", "\xff", strings.Repeat("x", 16384)} {
		id, _ := jsonrpc.MakeID(s)
		n := multiplexedRewriteSize(fields, "requestId", multiplexedIDSize(id))
		copyFields := map[string]json.RawMessage{"other": fields["other"]}
		copyFields["requestId"], _ = json.Marshal(id.Raw())
		wire, e := json.Marshal(copyFields)
		require.NoError(t, e)
		require.LessOrEqual(t, n, int64(len(wire)))
		require.Zero(t, testing.AllocsPerRun(10, func() { _ = multiplexedRewriteSize(fields, "requestId", multiplexedIDSize(id)) }))
	}
}

func TestMultiplexedCancellationIDDifferential(t *testing.T) {
	for _, raw := range []string{`""`, `"a\u0000"`, `0`, `-1`, `1.5`, `9007199254740993`, `1e100`, `null`, `true`, `{}`, `[]`} {
		var v any
		e := json.Unmarshal([]byte(raw), &v)
		require.NoError(t, e)
		id, e := jsonrpc.MakeID(v)
		msg, sdkErr := jsonrpc.DecodeMessage([]byte(`{"jsonrpc":"2.0","method":"ping","id":` + raw + "}"))
		if sdkErr != nil {
			require.True(t, e != nil || !id.IsValid(), raw)
			continue
		}
		require.NoError(t, e)
		require.Equal(t, msg.(*jsonrpc.Request).ID, id, raw)
	}
}

func TestMultiplexedRawSizeStringFastPath(t *testing.T) {
	for _, raw := range []string{`""`, `"plain text"`, `"a\nb"`, `"a\"b"`, ` "a b" `, `["a", "b"]`, `"中 文"`} {
		wire, err := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: mustRawSizeID(t), Result: []byte(raw)})
		require.NoError(t, err)
		id := mustRawSizeID(t)
		n := multiplexedResponseSizeLowerBound(&jsonrpc.Response{ID: id, Result: []byte(raw)}, id)
		require.LessOrEqual(t, n, int64(len(wire)))
	}
}

func mustRawSizeID(t *testing.T) jsonrpc.ID {
	t.Helper()
	id, err := jsonrpc.MakeID("id")
	require.NoError(t, err)
	return id
}
