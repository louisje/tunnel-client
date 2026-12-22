package mocktunnelservice

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/openai/tunnel-client/pkg/controlplane/wiretypes"
	"github.com/stretchr/testify/require"
)

func strictCommand(id string) CommandResponse {
	return CommandResponse{Command: NewCommand(id, json.RawMessage(`{"jsonrpc":"2.0","id":"shared","method":"ping"}`), nil), ExpectedResponses: []ExpectedResponse{{RequestID: id}}}
}

func TestStrictShardMatchingNegative(t *testing.T) {
	m := NewMockTunnelService(WithConcurrentCommands(), WithStrictShardMatching(), WithCommandResponses(strictCommand("alpha"), strictCommand("beta")))
	post := func(id string, tokens ...string) int {
		req := httptest.NewRequest(http.MethodPost, "/v1/tunnels/"+m.tunnelID+"/response", strings.NewReader(`{"request_id":"`+id+`","resp_code":200}`))
		req.Header.Set("Authorization", "Bearer "+m.apiKey)
		req.Header.Set("Accept", "application/json")
		req.Header.Set("Content-Type", "application/json")
		for _, token := range tokens {
			req.Header.Add(wiretypes.ShardTokenHeader, token)
		}
		w := httptest.NewRecorder()
		m.handleResponse(w, req)
		return w.Code
	}
	_, _, ok := m.nextCommandLocked()
	require.True(t, ok)
	require.Equal(t, 409, post("beta", "beta"))
	require.Equal(t, 400, post("alpha", "beta"))
	require.Equal(t, 400, post("alpha"))
	require.Equal(t, 400, post("alpha", "alpha", "alpha"))
	require.Equal(t, 409, post("unknown", "alpha"))
	require.Zero(t, m.script[0].responseIndex)
	_, _, ok = m.nextCommandLocked()
	require.True(t, ok)
	require.Equal(t, 200, post("beta", "beta"))
	require.Equal(t, 409, post("beta", "beta"))
	require.Zero(t, m.script[0].responseIndex)
	require.Equal(t, 200, post("alpha", "alpha"))
	require.Equal(t, 409, post("alpha", "alpha"))
	require.Len(t, m.received, 2)
	require.True(t, m.script[0].completed && m.script[1].completed)
}

func TestStrictDuplicateRequestID(t *testing.T) {
	m := NewMockTunnelService(WithConcurrentCommands(), WithStrictShardMatching(), WithCommandResponses(strictCommand("same"), strictCommand("same")))
	_, _, ok := m.nextCommandLocked()
	require.True(t, ok)
	require.PanicsWithValue(t, `duplicate strict request ID "same"`, func() { m.nextCommandLocked() })
	require.False(t, m.script[1].delivered)
}

func TestStrictSequentialRequestIDMismatch(t *testing.T) {
	m := NewMockTunnelService(WithStrictShardMatching(), WithCommandResponses(strictCommand("alpha"), strictCommand("beta")))
	post := func(id, token string) int {
		req := httptest.NewRequest(http.MethodPost, "/v1/tunnels/"+m.tunnelID+"/response", strings.NewReader(`{"request_id":"`+id+`","resp_code":200}`))
		req.Header.Set("Authorization", "Bearer "+m.apiKey)
		req.Header.Set("Accept", "application/json")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set(wiretypes.ShardTokenHeader, token)
		w := httptest.NewRecorder()
		m.handleResponse(w, req)
		return w.Code
	}
	_, _, ok := m.nextCommandLocked()
	require.True(t, ok)
	require.Equal(t, 409, post("beta", "alpha"))
	require.Equal(t, 409, post("unknown", "alpha"))
	require.Empty(t, m.received)
	require.Zero(t, m.script[0].responseIndex)
	require.Equal(t, 200, post("alpha", "alpha"))
	_, _, ok = m.nextCommandLocked()
	require.True(t, ok)
	require.Equal(t, 409, post("alpha", "beta"))
	require.Equal(t, 200, post("beta", "beta"))
	require.Len(t, m.received, 2)
}
