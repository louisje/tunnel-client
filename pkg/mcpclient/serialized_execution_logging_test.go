package mcpclient

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
)

func TestSerializedExecutionLogValidation(t *testing.T) {
	raw := json.RawMessage(`{"level":"info","logger":"execution","data":{"event":"execution.statusChanged","executionId":"12345678-1234-1234-1234-123456789abc","status":"running","background":true,"timestamp":123,"command":"secret"}}`)
	e, ok := parseLocalExecutionLog(raw)
	require.True(t, ok)
	require.Equal(t, "running", e.Status)
	for _, bad := range []string{`{}`, `{"logger":"execution","data":{"status":"running"}}`, `{"level":"info","logger":"execution","data":{"event":"execution.statusChanged","executionId":"12345678-1234-1234-1234-123456789abc","status":"running","timestamp":123}}`} {
		_, ok := parseLocalExecutionLog(json.RawMessage(bad))
		require.False(t, ok)
	}
	require.True(t, validLoggingCapability(json.RawMessage("{}")))
	require.False(t, validLoggingCapability(json.RawMessage("null")))
	require.False(t, validLoggingCapability(json.RawMessage("true")))
}

func TestSerializedExecutionLoggingNegotiation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	client, server := mcp.NewInMemoryTransports()
	peer, err := server.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	base, err := client.Connect(ctx)
	require.NoError(t, err)
	r := newSerializedPersistentReader(base)
	defer r.Close()
	id, _ := jsonrpc.MakeID("init")
	done := make(chan error, 1)
	go func() { done <- r.Write(ctx, &jsonrpc.Request{ID: id, Method: "initialize"}) }()
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, msg.(*jsonrpc.Request).ID)
	require.NoError(t, <-done)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: id, Result: json.RawMessage(`{"capabilities":{"logging":{}}}`)}))
	msg, err = r.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	go func() { done <- r.Write(ctx, &jsonrpc.Request{Method: initializedNotificationMethod}) }()
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, initializedNotificationMethod, msg.(*jsonrpc.Request).Method)
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	req := msg.(*jsonrpc.Request)
	require.Equal(t, "logging/setLevel", req.Method)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.ID, Result: json.RawMessage("{}")}))
	require.NoError(t, <-done)
	r.mu.Lock()
	enabled := r.loggingEnabled
	r.mu.Unlock()
	require.True(t, enabled)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/message", Params: json.RawMessage("{}")}))
	next, _ := jsonrpc.MakeID("next")
	go func() { done <- r.Write(ctx, &jsonrpc.Request{ID: next, Method: "tools/call"}) }()
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, next, msg.(*jsonrpc.Request).ID)
	require.NoError(t, <-done)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: next, Result: json.RawMessage("{}")}))
	msg, err = r.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, next, msg.(*jsonrpc.Response).ID)
}

func TestSerializedExecutionLogSinkFence(t *testing.T) {
	var buf bytes.Buffer
	owner := &stdioCommandTransport{active: true, generation: 2, logger: slog.New(slog.NewJSONHandler(&buf, nil))}
	raw := json.RawMessage(`{"level":"info","logger":"execution","data":{"event":"execution.statusChanged","executionId":"12345678-1234-1234-1234-123456789abc","status":"running","background":true,"timestamp":123,"command":"SECRET"}}`)
	stale := &serializedPersistentReader{Connection: &stdioGenerationConnection{owner: owner, generation: 1}}
	stale.logExecution(raw)
	require.Nil(t, owner.lifecycleLog.queue)
	current := &serializedPersistentReader{Connection: &stdioGenerationConnection{owner: owner, generation: 2}}
	current.logExecution(raw)
	// Wait for dequeue, then join the worker before inspecting the sink.
	require.Eventually(t, func() bool { return len(owner.lifecycleLog.queue) == 0 }, time.Second, time.Millisecond)
	owner.lifecycleLog.close()
	<-owner.lifecycleLog.done
	require.Contains(t, buf.String(), "execution.statusChanged")
	require.NotContains(t, buf.String(), "SECRET")
	require.Contains(t, buf.String(), `"generation":2`)
}

func TestSerializedExecutionLoggingUnsupported(t *testing.T) {
	f := newPersistentFixture()
	r := newSerializedPersistentReader(f)
	defer r.Close()
	r.negotiateLogging(context.Background())
	require.False(t, r.loggingAttempted)
}

func TestSerializedExecutionLoggingRejectedAndLate(t *testing.T) {
	for _, timeout := range []bool{false, true} {
		t.Run(fmt.Sprint(timeout), func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			client, server := mcp.NewInMemoryTransports()
			peer, err := server.Connect(ctx)
			require.NoError(t, err)
			defer peer.Close()
			base, err := client.Connect(ctx)
			require.NoError(t, err)
			r := newSerializedPersistentReader(base)
			defer r.Close()
			r.mu.Lock()
			r.loggingCap = true
			r.mu.Unlock()
			done := make(chan struct{})
			go func() { r.negotiateLogging(ctx); close(done) }()
			msg, err := peer.Read(ctx)
			require.NoError(t, err)
			id := msg.(*jsonrpc.Request).ID
			if !timeout {
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: id, Error: &jsonrpc.Error{Code: -32601, Message: "unsupported"}}))
			}
			select {
			case <-done:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			if timeout {
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: id, Result: json.RawMessage("{}")}))
			}
			next, _ := jsonrpc.MakeID("next")
			require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: next, Result: json.RawMessage("{}")}))
			msg, err = r.Read(ctx)
			require.NoError(t, err)
			require.Equal(t, next, msg.(*jsonrpc.Response).ID)
			r.mu.Lock()
			enabled := r.loggingEnabled
			r.mu.Unlock()
			require.False(t, enabled)
		})
	}
}
