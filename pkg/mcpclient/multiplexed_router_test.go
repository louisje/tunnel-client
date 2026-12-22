package mcpclient

import (
	"bufio"
	"context"
	"encoding/json"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"github.com/stretchr/testify/require"
	"io"
	"log/slog"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestMultiplexedRouterOutOfOrderAndIdle(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 4)
	defer r.Close()
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}))
	select {
	case n := <-r.idle:
		require.Equal(t, "notifications/terminal-toolkit/test", n.Method)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	type result struct {
		response *jsonrpc.Response
		err      error
	}
	slow, fast := make(chan result, 1), make(chan result, 1)
	go func() { v, e := r.call(ctx, &jsonrpc.Request{ID: id, Method: "slow"}); slow <- result{v, e} }()
	first, err := peer.Read(ctx)
	require.NoError(t, err)
	go func() { v, e := r.call(ctx, &jsonrpc.Request{ID: id, Method: "fast"}); fast <- result{v, e} }()
	second, err := peer.Read(ctx)
	require.NoError(t, err)
	x, y := first.(*jsonrpc.Request), second.(*jsonrpc.Request)
	require.NotEqual(t, x.ID, y.ID)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: y.ID, Result: []byte("{}")}))
	select {
	case v := <-fast:
		require.NoError(t, v.err)
		require.Equal(t, id, v.response.ID)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case <-slow:
		t.Fatal("slow completed prematurely")
	default:
	}
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: x.ID, Result: []byte("{}")}))
	select {
	case v := <-slow:
		require.NoError(t, v.err)
		require.Equal(t, id, v.response.ID)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}))
	select {
	case <-r.idle:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}

func TestMultiplexedAdapterCapacityAndShutdown(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 1)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	x, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer x.Close()
	y, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer y.Close()
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	writes := make(chan error, 1)
	go func() { _, e := x.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "slow"}); writes <- e }()
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-writes)
	_, err = y.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "fast"})
	require.ErrorContains(t, err, "pending limit")
	require.NoError(t, x.Close())
	z, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer z.Close()
	go func() { _, e := z.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "fast"}); writes <- e }()
	next, err := peer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-writes)
	require.NotEqual(t, msg.(*jsonrpc.Request).ID, next.(*jsonrpc.Request).ID)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	r.Close()
	_, err = z.Read(ctx)
	require.Error(t, err)
	_, err = tr.Connect(ctx)
	require.Error(t, err)
}

func TestMultiplexedAdapterPhysicalStdio(t *testing.T) {
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	base, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven-parallel"}})
	require.NoError(t, err)
	startStdioCommand(t, lifecycle.hooks[0])
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	conn, err := base.Connect(ctx)
	require.NoError(t, err)
	r := newMultiplexedRouter(ctx, conn, 4)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	select {
	case n := <-r.idle:
		require.Empty(t, n.Params)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	a, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer a.Close()
	b, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer b.Close()
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	_, err = a.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "baseline/slow"})
	require.NoError(t, err)
	select {
	case <-r.idle:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	_, err = b.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "baseline/fast"})
	require.NoError(t, err)
	// Fast must complete while the slow child handler is still sleeping.
	fastCtx, stop := context.WithTimeout(ctx, 200*time.Millisecond)
	defer stop()
	msg, err := b.Read(fastCtx)
	require.NoError(t, err)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	for _, c := range []ForwardingConnection{a} {
		msg, err := c.Read(ctx)
		require.NoError(t, err)
		require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	}
}

func TestMultiplexedAdapterPressure(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 8)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	id, err := jsonrpc.MakeID("duplicate")
	require.NoError(t, err)
	for round := 0; round < 8; round++ {
		cs := make([]ForwardingConnection, 8)
		ids := make([]jsonrpc.ID, 8)
		writes := make(chan error, 8)
		for i := range cs {
			c, e := tr.Connect(ctx)
			require.NoError(t, e)
			cs[i] = c
			go func(c ForwardingConnection) {
				_, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"})
				writes <- e
			}(c)
		}
		seen := map[jsonrpc.ID]bool{}
		for i := range ids {
			msg, e := peer.Read(ctx)
			require.NoError(t, e)
			ids[i] = msg.(*jsonrpc.Request).ID
			require.False(t, seen[ids[i]])
			seen[ids[i]] = true
		}
		for range cs {
			require.NoError(t, <-writes)
		}
		overflow, e := tr.Connect(ctx)
		require.NoError(t, e)
		_, e = overflow.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "overflow"})
		require.ErrorContains(t, e, "pending limit")
		require.NoError(t, overflow.Close())
		for i := len(ids) - 1; i >= 0; i-- {
			require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: ids[i], Result: []byte("{}")}))
		}
		for _, c := range cs {
			msg, e := c.Read(ctx)
			require.NoError(t, e)
			require.Equal(t, id, msg.(*jsonrpc.Response).ID)
			require.NoError(t, c.Close())
		}
	}
}

func TestMultiplexedAdapterCloseQueuedWrite(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	c, err := tr.Connect(ctx)
	require.NoError(t, err)
	id, err := jsonrpc.MakeID("queued")
	require.NoError(t, err)
	r.writeSlot <- struct{}{}
	defer func() { <-r.writeSlot }()
	done := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "queued"}); done <- e }()
	require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return len(r.pending) == 1 }, time.Second, time.Millisecond)
	require.NoError(t, c.Close())
	select {
	case e := <-done:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	r.mu.Lock()
	n := len(r.pending)
	r.mu.Unlock()
	require.Zero(t, n)
}

func TestMultiplexedAdapterDeadlineRetirement(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	id, err := jsonrpc.MakeID("reused")
	require.NoError(t, err)
	send := func() (ForwardingConnection, jsonrpc.ID) {
		c, e := tr.Connect(ctx)
		require.NoError(t, e)
		done := make(chan error, 1)
		go func() { _, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		return c, msg.(*jsonrpc.Request).ID
	}
	old, oldID := send()
	defer old.Close()
	current, currentID := send()
	defer current.Close()
	deadline, stop := context.WithCancel(ctx)
	stop()
	_, err = old.Read(deadline)
	require.ErrorIs(t, err, context.Canceled)
	require.True(t, old.(ResponseDeadlineRetiringConnection).RetireResponseDeadline())
	require.True(t, old.(ResponseDeadlineRetiringConnection).RetireResponseDeadline())
	next, nextID := send()
	defer next.Close()
	require.NotEqual(t, oldID, nextID)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: oldID, Result: []byte(`{"old":true}`)}))
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: nextID, Result: []byte(`{"next":true}`)}))
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: currentID, Result: []byte(`{"current":true}`)}))
	msg, err := next.Read(ctx)
	require.NoError(t, err)
	require.JSONEq(t, `{"next":true}`, string(msg.(*jsonrpc.Response).Result))
	msg, err = current.Read(ctx)
	require.NoError(t, err)
	require.JSONEq(t, `{"current":true}`, string(msg.(*jsonrpc.Response).Result))
}

func TestMultiplexedCancellationOwner(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 4)
	defer r.Close()
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	ownerA := tunnelctx.ContextWithSessionID(ctx, "A")
	ownerB := tunnelctx.ContextWithSessionID(ctx, "B")
	done := make(chan error, 2)
	go func() { _, e := r.call(ownerA, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	first, err := peer.Read(ctx)
	require.NoError(t, err)
	go func() { _, e := r.call(ownerB, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	second, err := peer.Read(ctx)
	require.NoError(t, err)
	n := &jsonrpc.Request{Method: "notifications/cancelled", Params: []byte(`{"requestId":"same"}`)}
	require.Error(t, r.cancelRequest(ctx, n))
	go func() { done <- r.cancelRequest(ownerA, n) }()
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	raw, err := jsonrpc.EncodeMessage(first)
	require.NoError(t, err)
	var envelope map[string]json.RawMessage
	require.NoError(t, json.Unmarshal(raw, &envelope))
	require.JSONEq(t, `{"requestId":`+string(envelope["id"])+`}`, string(msg.(*jsonrpc.Request).Params))
	require.NoError(t, <-done)
	for _, m := range []jsonrpc.Message{first, second} {
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: m.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	}
	require.NoError(t, <-done)
	require.NoError(t, <-done)
}

// Explicit write barrier avoids relying on SDK buffering behavior.
type muxBlockedWriteConnection struct {
	mcp.Connection
	entered chan struct{}
}

func (c *muxBlockedWriteConnection) Write(ctx context.Context, msg jsonrpc.Message) error {
	close(c.entered)
	<-ctx.Done()
	return ctx.Err()
}

func TestMultiplexedActiveWriteCancellation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	blocked := &muxBlockedWriteConnection{Connection: conn, entered: make(chan struct{})}
	r := newMultiplexedRouter(ctx, blocked, 2)
	defer r.Close()
	callCtx, stop := context.WithCancel(ctx)
	defer stop()
	id, err := jsonrpc.MakeID("blocked")
	require.NoError(t, err)
	done := make(chan error, 1)
	go func() { _, e := r.call(callCtx, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	select {
	case <-blocked.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	stop()
	select {
	case e := <-done:
		require.ErrorIs(t, e, context.Canceled)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	_, err = (&multiplexedForwardingTransport{router: r}).Connect(ctx)
	require.Error(t, err)
}

type muxObservedPipeWriter struct {
	*io.PipeWriter
	entered chan struct{}
}

func (w *muxObservedPipeWriter) Write(p []byte) (int, error) {
	close(w.entered)
	return w.PipeWriter.Write(p)
}

func TestMultiplexedRealPipeCancellation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	reader, serverWriter := io.Pipe()
	defer serverWriter.Close()
	defer reader.Close()
	serverReader, writer := io.Pipe()
	defer serverReader.Close()
	defer writer.Close()
	observed := &muxObservedPipeWriter{PipeWriter: writer, entered: make(chan struct{})}
	conn, err := (&mcp.IOTransport{Reader: reader, Writer: observed}).Connect(ctx)
	require.NoError(t, err)
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	callCtx, stop := context.WithCancel(ctx)
	defer stop()
	id, err := jsonrpc.MakeID("pipe")
	require.NoError(t, err)
	done := make(chan error, 1)
	go func() { _, e := r.call(callCtx, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	select {
	case <-observed.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	stop()
	select {
	case e := <-done:
		require.ErrorIs(t, e, context.Canceled)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}

func TestMultiplexedGenerationReplacement(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{}
	defer m.Close()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 2))
	old, err := m.Connect(ctx)
	require.NoError(t, err)
	defer old.Close()
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	done := make(chan error, 1)
	go func() { _, e := old.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	_, err = peer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-done)
	x, y := mcp.NewInMemoryTransports()
	fresh, err := x.Connect(ctx)
	require.NoError(t, err)
	freshPeer, err := y.Connect(ctx)
	require.NoError(t, err)
	defer freshPeer.Close()
	require.NoError(t, m.replace(ctx, 2, fresh, 2))
	_, err = old.Read(ctx)
	require.Error(t, err)
	next, err := m.Connect(ctx)
	require.NoError(t, err)
	defer next.Close()
	go func() { _, e := next.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
	msg, err := freshPeer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-done)
	require.NoError(t, freshPeer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	response, err := next.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, response.(*jsonrpc.Response).ID)
}

func TestMultiplexedInitializationBarrier(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	id, err := jsonrpc.MakeID("init")
	require.NoError(t, err)
	reject := func(method string) {
		c, e := m.Connect(ctx)
		require.NoError(t, e)
		defer c.Close()
		result, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: method})
		if method == "initialize" {
			require.Error(t, e)
			return
		}
		require.NoError(t, e)
		require.Equal(t, 409, result.StatusCode)
		require.NotNil(t, result.PreservedError)
		defer result.PreservedError.Release()
		require.EqualValues(t, -32002, result.PreservedError.Code())
		require.JSONEq(t, `{"jsonrpc":"2.0","id":"init","error":{"code":-32002,"message":"MCP server is not initialized; send initialize and notifications/initialized before operational requests","data":{"origin":"tunnel-client","error_type":"mcp_initialization_required"}}}`, string(result.PreservedError.Payload()))
	}
	reject("tools/list")
	c, err := m.Connect(ctx)
	require.NoError(t, err)
	defer c.Close()
	_, err = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize"})
	require.NoError(t, err)
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	reject("initialize")
	reject("tools/list")
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	_, err = c.Read(ctx)
	require.NoError(t, err)
	reject("tools/list")
	n, err := m.Connect(ctx)
	require.NoError(t, err)
	defer n.Close()
	_, err = n.Write(ctx, nil, &jsonrpc.Request{Method: initializedNotificationMethod})
	require.NoError(t, err)
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, initializedNotificationMethod, msg.(*jsonrpc.Request).Method)
	op, err := m.Connect(ctx)
	require.NoError(t, err)
	defer op.Close()
	_, err = op.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/list"})
	require.NoError(t, err)
	_, err = peer.Read(ctx)
	require.NoError(t, err)
	m.childLost(0)
	_, err = m.Connect(ctx)
	require.NoError(t, err)
	m.childLost(1)
	_, err = m.Connect(ctx)
	require.Error(t, err)
	x, y := mcp.NewInMemoryTransports()
	fresh, err := x.Connect(ctx)
	require.NoError(t, err)
	freshPeer, err := y.Connect(ctx)
	require.NoError(t, err)
	defer freshPeer.Close()
	require.NoError(t, m.replace(ctx, 2, fresh, 4))
	reject("tools/list")
	m.childLost(1)
	_, err = m.Connect(ctx)
	require.NoError(t, err)
}

func TestMultiplexedStdioFactoryRestart(t *testing.T) {
	for _, routerFailure := range []bool{false, true} {
		name := "child-kill"
		if routerFailure {
			name = "router-failure"
		}
		t.Run(name, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			lifecycle := &stubLifecycle{}
			child := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
			_, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}})
			require.NoError(t, err)
			f, err := newMultiplexedStdioFactory(ctx, child, 4)
			require.NoError(t, err)
			defer f.Close()
			startStdioCommand(t, lifecycle.hooks[0])
			old, err := f.Connect(ctx)
			require.NoError(t, err)
			defer old.Close()
			id, err := jsonrpc.MakeID("ping")
			require.NoError(t, err)
			_, err = old.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
			require.NoError(t, err)
			_, err = old.Read(ctx)
			require.NoError(t, err)
			generation := child.Generation()
			if routerFailure {
				f.manager.mu.Lock()
				router := f.manager.router
				f.manager.mu.Unlock()
				router.cancel()
			} else {
				proc, err := os.FindProcess(child.StdioRuntimeInfo().PID)
				require.NoError(t, err)
				require.NoError(t, proc.Kill())
			}
			require.Eventually(t, func() bool { return child.Generation() > generation+1 }, 10*time.Second, 20*time.Millisecond)
			var next ForwardingConnection
			require.Eventually(t, func() bool { var e error; next, e = f.Connect(ctx); return e == nil }, 5*time.Second, 20*time.Millisecond)
			defer next.Close()
			_, err = next.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
			require.NoError(t, err)
			_, err = next.Read(ctx)
			require.NoError(t, err)
			_, err = old.Read(ctx)
			require.Error(t, err)
			control, err := f.ConnectCancellationNotification(ctx)
			require.ErrorIs(t, err, errUnverifiedCancellationIdentity)
			require.Nil(t, control)
		})
	}
}

func TestMultiplexedShimAndRepeatedInitialize(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "first")
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true, shimInitialized: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	id, err := jsonrpc.MakeID("init")
	require.NoError(t, err)
	c, err := m.Connect(ctx)
	require.NoError(t, err)
	defer c.Close()
	req := &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")}
	written := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, req); written <- e }()
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-written)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	read := make(chan error, 1)
	go func() { _, e := c.Read(ctx); read <- e }()
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, <-read)
	require.Equal(t, initializedNotificationMethod, msg.(*jsonrpc.Request).Method)
	used, _, _ := m.budget.snapshot()
	require.EqualValues(t, 9+multiplexedHistoryEntryBytes, used)
	second, err := m.Connect(ctx)
	require.NoError(t, err)
	defer second.Close()
	_, err = second.Write(ctx, nil, req)
	require.NoError(t, err)
	encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: id, Result: []byte("{}")})
	require.NoError(t, e)
	used, _, _ = m.budget.snapshot()
	require.EqualValues(t, 9+int(multiplexedHistoryEntryBytes)+len(encoded)+len("initialize")+len("init")+len("first")+4, used)
	response, err := second.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, response.(*jsonrpc.Response).ID)
	response.(*jsonrpc.Response).Result[0] = 'x'
	m.router.mu.Lock()
	require.Equal(t, "{}", string(m.router.initResult))
	m.router.mu.Unlock()
	used, _, _ = m.budget.snapshot()
	require.EqualValues(t, 9+multiplexedHistoryEntryBytes, used)
	third, err := m.Connect(tunnelctx.ContextWithSessionID(ctx, "second"))
	require.NoError(t, err)
	defer third.Close()
	_, err = third.Write(tunnelctx.ContextWithSessionID(ctx, "second"), nil, req)
	require.Error(t, err)
	require.NoError(t, third.Close())
	m.Close()
	used, _, _ = m.budget.snapshot()
	require.Zero(t, used)
}

type cancellationWriteGate struct {
	mcp.Connection
	received chan struct{}
	release  chan struct{}
}

func (g *cancellationWriteGate) Write(ctx context.Context, msg jsonrpc.Message) error {
	if err := g.Connection.Write(ctx, msg); err != nil {
		return err
	}
	if req, ok := msg.(*jsonrpc.Request); ok && req.ID.IsValid() {
		close(g.received)
		select {
		case <-g.release:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	return nil
}
func TestMultiplexedCancellationDuringPhysicalWrite(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	gate := &cancellationWriteGate{Connection: conn, received: make(chan struct{}), release: make(chan struct{})}
	r := newMultiplexedRouter(ctx, gate, 2)
	defer r.Close()
	id, e := jsonrpc.MakeID("original")
	require.NoError(t, e)
	done := make(chan error, 2)
	go func() { _, _, e := r.begin(ctx, &jsonrpc.Request{ID: id, Method: "tools/list"}); done <- e }()
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	<-gate.received
	wire := msg.(*jsonrpc.Request).ID
	r.mu.Lock()
	require.True(t, r.pending[wire].sent)
	r.mu.Unlock()
	go func() {
		done <- r.cancelRequest(ctx, &jsonrpc.Request{Method: "notifications/cancelled", Params: []byte(`{"requestId":"original"}`)})
	}()
	close(gate.release)
	msg, e = peer.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, "notifications/cancelled", msg.(*jsonrpc.Request).Method)
	require.NoError(t, <-done)
	require.NoError(t, <-done)
}

func TestMultiplexedLogicalAdmission(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	id, e := jsonrpc.MakeID("admission")
	require.NoError(t, e)
	var cs []ForwardingConnection
	for i := 0; i < 3; i++ {
		c, e := tr.Connect(ctx)
		require.NoError(t, e)
		cs = append(cs, c)
		defer c.Close()
		if i < 2 {
			_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
			require.NoError(t, e)
			msg, e := peer.Read(ctx)
			require.NoError(t, e)
			require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
		}
	}
	require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return len(r.pending) == 0 }, time.Second, time.Millisecond)
	_, e = tr.Connect(ctx)
	require.ErrorContains(t, e, "logical connection limit")
	require.NoError(t, cs[0].Close())
	require.NoError(t, cs[0].Close())
	require.Nil(t, cs[0].(*multiplexedForwardingConnection).pending)
	c, e := tr.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	_, e = tr.Connect(ctx)
	require.ErrorContains(t, e, "logical connection limit")
	msg, e := cs[1].Read(ctx)
	require.NoError(t, e)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
}

func TestMultiplexedAdmissionAcrossGeneration(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{}
	defer m.Close()
	replace := func(g uint64) {
		a, b := mcp.NewInMemoryTransports()
		c, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, g, c, 1))
	}
	replace(1)
	old, e := m.Connect(ctx)
	require.NoError(t, e)
	defer old.Close()
	replace(2)
	current, e := m.Connect(ctx)
	require.NoError(t, e)
	defer current.Close()
	_, e = m.Connect(ctx)
	require.ErrorContains(t, e, "logical connection limit")
	require.NoError(t, old.Close())
	next, e := m.Connect(ctx)
	require.NoError(t, e)
	next.Close()
}
func TestMultiplexedReadCloseAndResponseLimit(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	id, e := jsonrpc.MakeID("read")
	require.NoError(t, e)
	send := func() (ForwardingConnection, jsonrpc.ID) {
		c, e := tr.Connect(ctx)
		require.NoError(t, e)
		_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
		require.NoError(t, e)
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		return c, msg.(*jsonrpc.Request).ID
	}
	c, _ := send()
	defer c.Close()
	done := make(chan error, 1)
	go func() { _, e := c.Read(ctx); done <- e }()
	raw := c.(*multiplexedForwardingConnection)
	require.Eventually(t, func() bool { raw.mu.Lock(); defer raw.mu.Unlock(); return raw.reading }, time.Second, time.Millisecond)
	used, _, _ := r.budget.snapshot()
	require.EqualValues(t, 8, used)
	_, e = c.Read(ctx)
	require.ErrorContains(t, e, "reader unavailable")
	require.NoError(t, c.Close())
	require.ErrorIs(t, <-done, io.ErrClosedPipe)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	next, wire := send()
	defer next.Close()
	// Keep the same oversized JSON payload without instrumenting 16 MiB
	// individual writes under the race detector.
	payload := []byte(string(byte(34)) + strings.Repeat("x", multiplexedResponseLimit-1) + string(byte(34)))
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire, Result: payload}))
	msg, e := next.Read(ctx)
	require.NoError(t, e)
	require.ErrorContains(t, msg.(*jsonrpc.Response).Error, "mailbox size limit")
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	_, e = next.Read(ctx)
	require.ErrorContains(t, e, "reader unavailable")
}

func TestMultiplexedAbandonedOwnerContext(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 1)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	owner, stop := context.WithCancel(ctx)
	c, e := tr.Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	stop()
	require.Eventually(t, func() bool { return len(r.handles) == 0 }, time.Second, time.Millisecond)
	require.NoError(t, c.Close())
	require.Zero(t, len(r.handles))
}

func TestMultiplexedRetiredInitializePreservation(t *testing.T) {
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
	require.NoError(t, m.replace(ctx, 1, conn, 2))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("init-preserve")
	require.NoError(t, e)
	written := make(chan error, 1)
	go func() {
		_, err := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
		written <- err
	}()
	req, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	raw := c.(*multiplexedForwardingConnection)
	require.Eventually(t, func() bool { return len(raw.pending.result) == 1 }, time.Second, time.Millisecond)
	m.childLost(1)
	msg, e := c.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	require.JSONEq(t, "{}", string(msg.(*jsonrpc.Response).Result))
}

func TestMultiplexedOwnerCancellationBufferedResponse(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 1)
	defer r.Close()
	owner, stop := context.WithCancel(ctx)
	defer stop()
	c, e := (&multiplexedForwardingTransport{router: r}).Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("owner")
	require.NoError(t, e)
	_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
	require.NoError(t, e)
	req, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	raw := c.(*multiplexedForwardingConnection)
	require.Eventually(t, func() bool { return len(raw.pending.result) == 1 }, time.Second, time.Millisecond)
	stop()
	require.Eventually(t, func() bool { return len(r.handles) == 0 }, time.Second, time.Millisecond)
	raw.mu.Lock()
	require.Nil(t, raw.pending)
	raw.mu.Unlock()
	_, e = c.Read(ctx)
	require.Error(t, e)
}

func TestMultiplexedErrorDataPreservation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	for _, oversized := range []bool{false, true} {
		c, e := (&multiplexedForwardingTransport{router: r}).Connect(ctx)
		require.NoError(t, e)
		id, e := jsonrpc.MakeID("error-data")
		require.NoError(t, e)
		_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
		require.NoError(t, e)
		req, e := peer.Read(ctx)
		require.NoError(t, e)
		data := json.RawMessage(`{"detail":[1,"two"]}`)
		if oversized {
			data = json.RawMessage("\"" + strings.Repeat("x", multiplexedResponseLimit) + "\"")
		}
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.(*jsonrpc.Request).ID, Error: &jsonrpc.Error{Code: -32001, Message: "fixture", Data: data}}))
		msg, e := c.Read(ctx)
		require.NoError(t, e)
		resp := msg.(*jsonrpc.Response)
		require.Equal(t, id, resp.ID)
		if oversized {
			require.ErrorContains(t, resp.Error, "mailbox size limit")
		} else {
			var wire *jsonrpc.Error
			require.ErrorAs(t, resp.Error, &wire)
			require.Equal(t, int64(-32001), wire.Code)
			require.Equal(t, "fixture", wire.Message)
			require.JSONEq(t, string(data), string(wire.Data))
		}
		require.NoError(t, c.Close())
	}
}

func TestMultiplexedOversizedPhysicalChild(t *testing.T) {
	if len(os.Args) == 4 && os.Args[3] == "oversized-frame" {
		scanner := bufio.NewScanner(os.Stdin)
		for scanner.Scan() {
			msg, e := jsonrpc.DecodeMessage(scanner.Bytes())
			if e != nil {
				os.Exit(2)
			}
			req := msg.(*jsonrpc.Request)
			data := []byte("\"" + strings.Repeat("x", multiplexedResponseLimit) + "\"")
			frame, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: req.ID, Result: data})
			if e != nil {
				os.Exit(3)
			}
			_, _ = os.Stdout.Write(append(frame, '\n'))
		}
		os.Exit(0)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	_, e := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMultiplexedOversizedPhysicalChild$", "--", "oversized-frame"}})
	require.NoError(t, e)
	f, e := newMultiplexedStdioFactory(ctx, child, 2)
	require.NoError(t, e)
	defer f.Close()
	startStdioCommand(t, lifecycle.hooks[0])
	c, e := f.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	r := c.(*multiplexedForwardingConnection).router
	id, e := jsonrpc.MakeID("oversized")
	require.NoError(t, e)
	_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
	require.NoError(t, e)
	msg, e := c.Read(ctx)
	require.Error(t, e)
	require.Nil(t, msg)
	<-r.done
	r.mu.Lock()
	terminal := r.terminal
	r.mu.Unlock()
	require.ErrorContains(t, terminal, "frame exceeds")
}

type initializedRetirementGate struct {
	mcp.Connection
	entered chan struct{}
}

func (g *initializedRetirementGate) Write(ctx context.Context, msg jsonrpc.Message) error {
	if req, ok := msg.(*jsonrpc.Request); ok && req.Method == initializedNotificationMethod {
		close(g.entered)
		<-ctx.Done()
		return ctx.Err()
	}
	return g.Connection.Write(ctx, msg)
}

func TestMultiplexedInitializeRetirementDuringShim(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	gate := &initializedRetirementGate{Connection: conn, entered: make(chan struct{})}
	m := &multiplexedGenerationManager{requireInit: true, shimInitialized: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, gate, 2))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("shim-retire")
	require.NoError(t, e)
	written := make(chan error, 1)
	go func() {
		_, err := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
		written <- err
	}()
	req, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	type outcome struct {
		msg jsonrpc.Message
		err error
	}
	done := make(chan outcome, 1)
	go func() { msg, err := c.Read(ctx); done <- outcome{msg, err} }()
	select {
	case <-gate.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	m.childLost(1)
	select {
	case result := <-done:
		require.NoError(t, result.err)
		require.Equal(t, id, result.msg.(*jsonrpc.Response).ID)
		require.JSONEq(t, "{}", string(result.msg.(*jsonrpc.Response).Result))
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}

func TestMultiplexedOwnerContractAdmission(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 1)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	canceled, stop := context.WithCancel(ctx)
	stop()
	expired, stopExpired := context.WithDeadline(ctx, time.Now().Add(-time.Second))
	defer stopExpired()
	for _, owner := range []context.Context{context.Background(), context.TODO(), context.WithoutCancel(ctx), canceled, expired} {
		c, err := tr.Connect(owner)
		require.Nil(t, c)
		if owner.Err() != nil {
			require.ErrorIs(t, err, owner.Err())
		} else {
			require.ErrorIs(t, err, ErrNoncancelableOwnerContext)
		}
		require.Empty(t, r.handles)
	}
	for i := 0; i < 32; i++ {
		owner, stop := context.WithCancel(ctx)
		c, err := tr.Connect(owner)
		require.NoError(t, err)
		var wg sync.WaitGroup
		wg.Add(3)
		go func() { defer wg.Done(); stop() }()
		for j := 0; j < 2; j++ {
			go func() { defer wg.Done(); _ = c.Close() }()
		}
		wg.Wait()
		require.Empty(t, r.handles)
	}
	c, err := tr.Connect(ctx)
	require.NoError(t, err)
	require.NoError(t, c.Close())
}

func TestMultiplexedOwnerReplacementRace(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{}
	defer m.Close()
	pair := func() (mcp.Connection, mcp.Connection) {
		a, b := mcp.NewInMemoryTransports()
		c, e := a.Connect(ctx)
		require.NoError(t, e)
		p, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { _ = p.Close() })
		return c, p
	}
	physical, peer := pair()
	require.NoError(t, m.replace(ctx, 1, physical, 1))
	id, e := jsonrpc.MakeID("owner-replacement")
	require.NoError(t, e)
	for g := uint64(2); g <= 17; g++ {
		oldRouter := m.router
		owner, stop := context.WithCancel(ctx)
		old, e := m.Connect(owner)
		require.NoError(t, e)
		t.Cleanup(func() { stop(); _ = old.Close() })
		done := make(chan error, 1)
		go func() { _, e := old.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
		_, e = peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		oldRouter.mu.Lock()
		pending := len(oldRouter.pending)
		oldRouter.mu.Unlock()
		require.Equal(t, 1, pending)
		// Keep an independent slot occupied to detect accidental double release.
		survivor, e := m.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { _ = survivor.Close() })
		nextPhysical, nextPeer := pair()
		start := make(chan struct{})
		replaced := make(chan error, 1)
		closed := make(chan error, 1)
		var ready sync.WaitGroup
		ready.Add(3)
		go func() { ready.Done(); <-start; stop() }()
		go func() { ready.Done(); <-start; replaced <- m.replace(ctx, g, nextPhysical, 1) }()
		go func() { ready.Done(); <-start; closed <- old.Close() }()
		ready.Wait()
		close(start)
		require.NoError(t, <-replaced)
		require.NoError(t, <-closed)
		require.NoError(t, old.Close())
		require.Len(t, m.handles, 1)
		oldRouter.mu.Lock()
		pending = len(oldRouter.pending)
		oldRouter.mu.Unlock()
		require.Zero(t, pending)
		select {
		case <-oldRouter.done:
		default:
			t.Fatal("retired reader not joined")
		}
		m.childLost(g - 1)
		require.Equal(t, g, m.generation)
		fresh, e := m.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { _ = fresh.Close() })
		require.Len(t, m.handles, 2)
		go func() { _, e := fresh.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
		msg, e := nextPeer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		require.NoError(t, nextPeer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
		resp, e := fresh.Read(ctx)
		require.NoError(t, e)
		require.Equal(t, id, resp.(*jsonrpc.Response).ID)
		require.NoError(t, fresh.Close())
		require.NoError(t, survivor.Close())
		require.Empty(t, m.handles)
		peer = nextPeer
	}
}

func TestMultiplexedOwnerBlockedIO(t *testing.T) {
	for _, mode := range []string{"read", "queued-write", "active-write"} {
		t.Run(mode, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			gate := &muxBlockedWriteConnection{Connection: conn, entered: make(chan struct{})}
			var physical mcp.Connection = conn
			if mode == "active-write" {
				physical = gate
			}
			r := newMultiplexedRouter(ctx, physical, 2)
			defer r.Close()
			owner, stop := context.WithCancel(ctx)
			defer stop()
			c, e := (&multiplexedForwardingTransport{router: r}).Connect(owner)
			require.NoError(t, e)
			defer c.Close()
			logical := c.(*multiplexedForwardingConnection)
			id, e := jsonrpc.MakeID("owner-io")
			require.NoError(t, e)
			if mode == "queued-write" {
				r.writeSlot <- struct{}{}
				defer func() { <-r.writeSlot }()
			}
			done := make(chan error, 1)
			go func() { _, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "test"}); done <- e }()
			switch mode {
			case "read":
				_, e = peer.Read(ctx)
				require.NoError(t, e)
				require.NoError(t, <-done)
				go func() { _, e := c.Read(ctx); done <- e }()
				require.Eventually(t, func() bool { logical.mu.Lock(); defer logical.mu.Unlock(); return logical.reading }, time.Second, time.Millisecond)
			case "queued-write":
				require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return len(r.pending) == 1 }, time.Second, time.Millisecond)
			case "active-write":
				select {
				case <-gate.entered:
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
			}
			stop()
			select {
			case e := <-done:
				require.Error(t, e)
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			require.Eventually(t, func() bool { return len(r.handles) == 0 }, time.Second, time.Millisecond)
			r.mu.Lock()
			n := len(r.pending)
			r.mu.Unlock()
			require.Zero(t, n)
			require.NoError(t, c.Close())
			require.Empty(t, r.handles)
			if mode == "active-write" {
				select {
				case <-r.done:
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
			} else {
				require.NoError(t, r.ctx.Err())
				next, e := (&multiplexedForwardingTransport{router: r}).Connect(ctx)
				require.NoError(t, e)
				require.NoError(t, next.Close())
			}
		})
	}
}

func TestMultiplexedRestoredResponseIDSizeLimit(t *testing.T) {
	wire, e := jsonrpc.MakeID("mux-1")
	require.NoError(t, e)
	original, e := jsonrpc.MakeID(strings.Repeat("x", 4096))
	require.NoError(t, e)
	resp := &jsonrpc.Response{ID: wire, Result: []byte(`"ok"`)}
	encoded, e := jsonrpc.EncodeMessage(resp)
	require.NoError(t, e)
	require.False(t, multiplexedResponseOversized(resp, wire, len(encoded)))
	require.True(t, multiplexedResponseOversized(resp, original, len(encoded)))
	require.Equal(t, wire, resp.ID)
}

func TestMultiplexedUnrepresentableFallback(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newMultiplexedRouter(ctx, conn, 2)
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	// Escaped ID exceeds the encoded budget despite a smaller raw string.
	huge, e := jsonrpc.MakeID(strings.Repeat("\x00", multiplexedResponseLimit/6+1))
	require.NoError(t, e)
	small, e := jsonrpc.MakeID("survivor")
	require.NoError(t, e)
	send := func(id jsonrpc.ID) (ForwardingConnection, jsonrpc.ID) {
		c, e := tr.Connect(ctx)
		require.NoError(t, e)
		_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
		require.NoError(t, e)
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		return c, msg.(*jsonrpc.Request).ID
	}
	bad, badWire := send(huge)
	defer bad.Close()
	good, goodWire := send(small)
	defer good.Close()
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: badWire, Result: []byte("{}")}))
	msg, e := bad.Read(ctx)
	require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
	require.Nil(t, msg)
	_, e = bad.Read(ctx)
	require.ErrorContains(t, e, "reader unavailable")
	require.NoError(t, bad.Close())
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: goodWire, Result: []byte("{}")}))
	msg, e = good.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, small, msg.(*jsonrpc.Response).ID)
	require.NoError(t, good.Close())
	next, wire := send(small)
	defer next.Close()
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire, Result: []byte("{}")}))
	msg, e = next.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, small, msg.(*jsonrpc.Response).ID)
	require.NoError(t, r.ctx.Err())
}

func TestMultiplexedOversizedInitializePaths(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	r := newConfiguredMultiplexedRouter(ctx, conn, 2, func(r *multiplexedRouter) { r.requireInit = true })
	defer r.Close()
	tr := &multiplexedForwardingTransport{router: r}
	id, e := jsonrpc.MakeID(strings.Repeat("\x00", multiplexedResponseLimit/6+1))
	require.NoError(t, e)
	c, e := tr.Connect(ctx)
	require.NoError(t, e)
	wr, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/list"})
	require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
	require.Nil(t, wr.PreservedError)
	require.NoError(t, c.Close())
	r.mu.Lock()
	r.initState = 3
	r.initOwner = "owner"
	r.initParams = []byte("{}")
	r.initResult = []byte("{}")
	r.mu.Unlock()
	c, e = tr.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
	require.NoError(t, e)
	msg, e := c.Read(ctx)
	require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
	require.Nil(t, msg)
	require.NoError(t, r.ctx.Err())
}

func TestMultiplexedContractGlobalInitialize(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	ownerA := tunnelctx.ContextWithSessionID(ctx, "A")
	ownerB := tunnelctx.ContextWithSessionID(ctx, "B")
	c, e := m.Connect(ownerA)
	require.NoError(t, e)
	defer c.Close()
	id, _ := jsonrpc.MakeID("init")
	_, e = c.Write(ownerA, nil, &jsonrpc.Request{ID: id, Method: "initialize"})
	require.NoError(t, e)
	q, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: q.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	_, e = c.Read(ownerA)
	require.NoError(t, e)
	n, e := m.Connect(ownerB)
	require.NoError(t, e)
	defer n.Close()
	_, e = n.Write(ownerB, nil, &jsonrpc.Request{Method: initializedNotificationMethod})
	require.NoError(t, e)
	q, e = peer.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, initializedNotificationMethod, q.(*jsonrpc.Request).Method)
	require.NoError(t, m.router.initialized(ownerB, &jsonrpc.Request{Method: initializedNotificationMethod}))
	for _, owner := range []context.Context{ownerB, ownerA} {
		cached, e := m.Connect(owner)
		require.NoError(t, e)
		_, e = cached.Write(owner, nil, &jsonrpc.Request{ID: id, Method: "initialize"})
		if owner == ownerB {
			require.ErrorContains(t, e, "initialize already started")
		} else {
			require.NoError(t, e)
			msg, e := cached.Read(owner)
			require.NoError(t, e)
			require.Equal(t, id, msg.(*jsonrpc.Response).ID)
			require.JSONEq(t, "{}", string(msg.(*jsonrpc.Response).Result))
		}
		require.NoError(t, cached.Close())
	}

	op, e := m.Connect(ownerB)
	require.NoError(t, e)
	defer op.Close()
	_, e = op.Write(ownerB, nil, &jsonrpc.Request{ID: id, Method: "tools/list"})
	require.NoError(t, e)
	q, e = peer.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, "tools/list", q.(*jsonrpc.Request).Method)
}

func TestMultiplexedContractForwardingNormalization(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	f := &stressMixedFaultConnection{Connection: conn, reads: make(chan jsonrpc.Message), readFault: make(chan struct{})}
	r := newMultiplexedRouter(ctx, f, 4)
	defer r.Close()
	c, e := (&multiplexedForwardingTransport{router: r}).Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, _ := jsonrpc.MakeID("fault")
	_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
	require.NoError(t, e)
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	close(f.readFault)
	<-r.done
	_, e = c.Read(ctx)
	require.ErrorIs(t, e, io.ErrClosedPipe)
	require.ErrorIs(t, r.terminal, stressReadFault)
	p := &multiplexedPending{result: make(chan *jsonrpc.Response, 1)}
	_, e = r.await(ctx, p)
	require.ErrorIs(t, e, stressReadFault)
}

func TestMultiplexedContractCancellationReady(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	r := &multiplexedRouter{done: make(chan struct{}), budget: newMultiplexedMemoryBudget(1024)}
	p := &multiplexedPending{result: make(chan *jsonrpc.Response, 1)}
	_, e := r.await(ctx, p)
	require.ErrorIs(t, e, context.Canceled)
	id, _ := jsonrpc.MakeID("ready")
	resp := &jsonrpc.Response{ID: id, Result: []byte("{}")}
	p.result <- resp
	got, e := r.await(ctx, p)
	require.ErrorIs(t, e, context.Canceled)
	require.Nil(t, got)
}
