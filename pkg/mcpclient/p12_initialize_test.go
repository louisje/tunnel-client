package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"github.com/stretchr/testify/require"
	"testing"
	"time"
)

func TestP12ControlPlaneInitialize(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	owner := tunnelctx.ContextWithSessionID(ctx, "owner")
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	id, e := jsonrpc.MakeID(float64(0))
	require.NoError(t, e)
	params := func(deadline string) []byte {
		return []byte(`{"protocolVersion":"2025-11-25","clientInfo":{"name":"openai-mcp","version":"1.0.0"},"capabilities":{"experimental":{"openai/visibility":{"enabled":true}}},"_meta":{"terminal-toolkit/responseDeadline":{"deadline":"` + deadline + `","remainingMs":119496,"timeoutMs":119497}}}`)
	}
	req := &jsonrpc.Request{ID: id, Method: "initialize", Params: params("2026-12-23T06:14:33Z")}
	c, e := m.Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	done := make(chan error, 1)
	go func() { _, e := c.Write(owner, nil, req); done <- e }()
	q, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-done)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: q.(*jsonrpc.Request).ID, Result: []byte(`{"protocolVersion":"2025-11-25"}`)}))
	_, e = c.Read(owner)
	require.NoError(t, e)
	go func() { done <- m.router.initialized(owner, &jsonrpc.Request{Method: initializedNotificationMethod}) }()
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-done)
	req.Params = params("2026-12-23T06:15:33Z")
	for _, o := range []context.Context{ctx, tunnelctx.ContextWithSessionID(ctx, "other"), owner} {
		c, e := m.Connect(o)
		require.NoError(t, e)
		_, e = c.Write(o, nil, req)
		if o != owner {
			require.ErrorContains(t, e, "initialize already started")
		} else {
			require.NoError(t, e)
			r, e := c.Read(o)
			require.NoError(t, e)
			require.Equal(t, id, r.(*jsonrpc.Response).ID)
		}
		require.NoError(t, c.Close())
	}
}

func TestP12InitializeIdentityBoundaries(t *testing.T) {
	a := []byte(`{"protocolVersion":"2025-11-25","_meta":{"terminal-toolkit/responseDeadline":1,"other":true}}`)
	require.True(t, sameInitializeIdentity(a, []byte(`{"protocolVersion":"2025-11-25","_meta":{"terminal-toolkit/responseDeadline":2,"other":true}}`)))
	require.False(t, sameInitializeIdentity(a, []byte(`{"protocolVersion":"2025-11-25","_meta":{"terminal-toolkit/responseDeadline":2,"other":false}}`)))
	require.False(t, sameInitializeIdentity(a, []byte(`{"protocolVersion":"2025-03-26","_meta":{"terminal-toolkit/responseDeadline":2,"other":true}}`)))
	require.False(t, sameInitializeIdentity(a, []byte(`{"protocolVersion":"2025-11-25","_meta":{"other":false,"other":true}}`)))
	require.False(t, sameInitializeIdentity(a, make([]byte, 65537)))
}

func TestP12RepeatedInitializeWithoutSessionID(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true, shimInitialized: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	id, e := jsonrpc.MakeID(float64(0))
	require.NoError(t, e)
	first := &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte(`{"protocolVersion":"2025-11-25","_meta":{"terminal-toolkit/responseDeadline":{"deadline":"first"}}}`)}
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	done := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, first); done <- e }()
	q, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-done)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: q.(*jsonrpc.Request).ID, Result: []byte(`{"protocolVersion":"2025-11-25"}`)}))
	go func() { _, e := c.Read(ctx); done <- e }()
	q, e = peer.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, initializedNotificationMethod, q.(*jsonrpc.Request).Method)
	require.NoError(t, <-done)
	second := &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte(`{"protocolVersion":"2025-11-25","_meta":{"terminal-toolkit/responseDeadline":{"deadline":"second"}}}`)}
	for _, tc := range []struct {
		name string
		ctx  context.Context
		req  *jsonrpc.Request
		ok   bool
	}{
		{"unowned retry", ctx, second, true},
		{"different owner", tunnelctx.ContextWithSessionID(ctx, "other"), second, false},
		{"different parameters", ctx, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte(`{"protocolVersion":"2024-11-05"}`)}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c, e := m.Connect(tc.ctx)
			require.NoError(t, e)
			defer c.Close()
			_, e = c.Write(tc.ctx, nil, tc.req)
			if !tc.ok {
				require.ErrorIs(t, e, ErrMultiplexedInitializeConflict)
				return
			}
			require.NoError(t, e)
			r, e := c.Read(tc.ctx)
			require.NoError(t, e)
			require.Equal(t, id, r.(*jsonrpc.Response).ID)
			require.JSONEq(t, `{"protocolVersion":"2025-11-25"}`, string(r.(*jsonrpc.Response).Result))
		})
	}
}

func TestP12PhysicalInitializeNegotiation(t *testing.T) {
	codex := []byte(`{"protocolVersion":"2025-11-25","clientInfo":{"name":"openai-mcp (Codex)","version":"1.0.0"},"capabilities":{"experimental":{"openai/visibility":{"enabled":true}},"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":["text/html;profile=mcp-app"]},"openai/form":{}}},"_meta":{"terminal-toolkit/responseDeadline":{"deadline":"first"}}}`)
	openai := []byte(`{"protocolVersion":"2025-11-25","clientInfo":{"name":"openai-mcp","version":"1.0.0"},"capabilities":{"experimental":{"openai/visibility":{"enabled":true}},"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":["text/html;profile=mcp-app"]}}},"_meta":{"terminal-toolkit/responseDeadline":{"deadline":"second"}}}`)
	require.True(t, samePhysicalInitialize(codex, openai))
	require.True(t, samePhysicalInitialize(openai, codex))
	require.False(t, samePhysicalInitialize(codex, []byte(`{"protocolVersion":"2024-11-05","clientInfo":{},"capabilities":{}}`)))
	require.False(t, samePhysicalInitialize(codex, []byte(`{"protocolVersion":"2025-11-25","clientInfo":null,"capabilities":{}}`)))
	require.False(t, samePhysicalInitialize(codex, []byte(`{"protocolVersion":"2025-11-25","clientInfo":{},"capabilities":{},"_meta":{"other":true}}`)))
}
