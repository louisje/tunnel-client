package mcpclient

import (
	"bytes"
	"context"
	"encoding/json"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"github.com/stretchr/testify/require"
	"log/slog"
	"strings"
	"testing"
	"time"
)

func TestMultiplexedNotificationIsolation(t *testing.T) {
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
	id, e := jsonrpc.MakeID("same")
	require.NoError(t, e)
	done := make(chan error, 1)
	calls := make([]ForwardingConnection, 2)
	ids := make([]jsonrpc.ID, 2)
	for i, owner := range []string{"A", "B"} {
		c, e := tr.Connect(ctx)
		require.NoError(t, e)
		defer c.Close()
		calls[i] = c
		callCtx := tunnelctx.ContextWithSessionID(ctx, owner)
		go func() {
			_, e := c.Write(callCtx, nil, &jsonrpc.Request{ID: id, Method: "tools/call", Params: []byte(`{"_meta":{"progressToken":"same"}}`)})
			done <- e
		}()
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		req := msg.(*jsonrpc.Request)
		ids[i] = req.ID
		var p struct {
			Meta map[string]any `json:"_meta"`
		}
		require.NoError(t, json.Unmarshal(req.Params, &p))
		require.Equal(t, req.ID.Raw(), p.Meta["progressToken"])
	}
	payload, _ := json.Marshal(map[string]any{"progressToken": ids[1].Raw(), "progress": 1})
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/progress", Params: payload}))
	msg, e := calls[1].Read(ctx)
	require.NoError(t, e)
	require.JSONEq(t, `{"progressToken":"same","progress":1}`, string(msg.(*jsonrpc.Request).Params))
	short, stop := context.WithTimeout(ctx, 30*time.Millisecond)
	defer stop()
	_, e = calls[0].Read(short)
	require.ErrorIs(t, e, context.DeadlineExceeded)
	ackEarly, _ := json.Marshal(map[string]any{"requestId": ids[0].Raw()})
	r.routeNotification(&jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: ackEarly})
	control := calls[0].(interface {
		SendResponseTimeoutWarning(context.Context, json.RawMessage) error
	})
	require.Error(t, control.SendResponseTimeoutWarning(ctx, []byte("invalid")))
	go func() {
		done <- control.SendResponseTimeoutWarning(ctx, []byte(`{"requestId":"same","remainingMs":100}`))
	}()
	msg, e = peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-done)
	n := msg.(*jsonrpc.Request)
	require.Equal(t, "notifications/tunnel/response_timeout_warning", n.Method)
	var p map[string]any
	require.NoError(t, json.Unmarshal(n.Params, &p))
	require.Equal(t, ids[0].Raw(), p["requestId"])
	ack, _ := json.Marshal(map[string]any{"requestId": ids[0].Raw()})
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: ack}))
	msg, e = calls[0].Read(ctx)
	require.NoError(t, e)
	require.JSONEq(t, `{"requestId":"same"}`, string(msg.(*jsonrpc.Request).Params))
	for i := 0; i < 5; i++ {
		r.routeNotification(&jsonrpc.Request{Method: "notifications/terminal-toolkit/test"})
	}
	r.routeNotification(&jsonrpc.Request{Method: "notifications/unknown"})
	r.mu.Lock()
	require.Equal(t, 2, len(r.idle))
	require.EqualValues(t, 5, r.notificationDrops)
	r.mu.Unlock()
	r.routeNotification(&jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: ack})
	for i := 0; i < 1000; i++ {
		r.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: payload})
	}
	r.mu.Lock()
	require.Equal(t, 8, len(r.pending[ids[1]].notifications))
	require.EqualValues(t, 998, r.notificationDrops)
	r.mu.Unlock()
	for i, c := range calls {
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: ids[i], Result: []byte("{}")}))
		if i == 1 {
			for j := 0; j < 8; j++ {
				msg, e := c.Read(ctx)
				require.NoError(t, e)
				require.IsType(t, &jsonrpc.Request{}, msg)
			}
		}
		msg, e := c.Read(ctx)
		require.NoError(t, e)
		require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	}
}

func TestMultiplexedLocalLogRedaction(t *testing.T) {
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
	var buf bytes.Buffer
	logger := slog.New(slog.NewTextHandler(&buf, nil))
	r.routeNotification(&jsonrpc.Request{Method: "notifications/terminal-toolkit/execution", Params: []byte(`{"secret":"private-token"}`)})
	r.routeNotification(&jsonrpc.Request{Method: "notifications/terminal-toolkit/private-token"})
	used, _, _ := r.budget.snapshot()
	require.Equal(t, int64(len("notifications/terminal-toolkit/execution")), used)
	// Wait for the actual log write, not merely mailbox dequeue.
	done := make(chan struct{})
	go func() { r.consumeLocalNotifications(logger); close(done) }()
	require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return r.idleLogged == 1 }, time.Second, time.Millisecond)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	r.mu.Lock()
	require.Empty(t, r.notificationLeases)
	r.mu.Unlock()
	r.Close()
	<-done
	require.Contains(t, buf.String(), "notifications/terminal-toolkit/execution")
	require.False(t, strings.Contains(buf.String(), "private-token"))
}

func TestMultiplexedQueuedWarningRetirement(t *testing.T) {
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
	c, e := tr.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("original")
	require.NoError(t, e)
	done := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/call"}); done <- e }()
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-done)
	wire := msg.(*jsonrpc.Request).ID
	r.writeSlot <- struct{}{}
	control := c.(interface {
		SendResponseTimeoutWarning(context.Context, json.RawMessage) error
	})
	go func() { done <- control.SendResponseTimeoutWarning(ctx, []byte("{}")) }()
	ack, _ := json.Marshal(map[string]any{"requestId": wire.Raw()})
	r.routeNotification(&jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: ack})
	r.mu.Lock()
	require.False(t, r.pending[wire].warningPending)
	require.EqualValues(t, 1, r.notificationDrops)
	r.mu.Unlock()
	require.NoError(t, c.Close())
	<-r.writeSlot
	require.ErrorIs(t, <-done, context.Canceled)
	r.routeNotification(&jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: ack})
	r.mu.Lock()
	require.EqualValues(t, 2, r.notificationDrops)
	r.mu.Unlock()
}

func TestMultiplexedConsumerGenerationJoin(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{}
	defer m.Close()
	logger := slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil))
	var previous *multiplexedRouter
	for gen := uint64(1); gen <= 3; gen++ {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		defer peer.Close()
		require.NoError(t, m.replace(ctx, gen, conn, 2))
		if previous != nil {
			select {
			case <-previous.consumerDone:
			default:
				t.Fatal("old consumer not joined")
			}
		}
		r := m.router
		r.startLocalConsumer(logger)
		done := r.consumerDone
		require.NotNil(t, done)
		r.startLocalConsumer(logger)
		require.Equal(t, done, r.consumerDone)
		previous = r
	}
	m.Close()
	select {
	case <-previous.consumerDone:
	default:
		t.Fatal("consumer not joined on close")
	}
	previous.startLocalConsumer(logger)
}

func TestMultiplexedBlockedLoggerShutdown(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{}
	defer m.Close()
	entered := make(chan struct{})
	release := make(chan struct{})
	defer close(release)
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 2))
	old := m.router
	done := make(chan struct{})
	go func() { defer close(done); old.logLocal(func() { close(entered); <-release }) }()
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("logger not entered")
	}
	a2, b2 := mcp.NewInMemoryTransports()
	conn2, e := a2.Connect(ctx)
	require.NoError(t, e)
	peer2, e := b2.Connect(ctx)
	require.NoError(t, e)
	defer peer2.Close()
	replaced := make(chan error, 1)
	go func() { replaced <- m.replace(ctx, 2, conn2, 2) }()
	select {
	case e := <-replaced:
		require.NoError(t, e)
	case <-ctx.Done():
		t.Fatal("replacement blocked")
	}
	select {
	case <-done:
	case <-ctx.Done():
		t.Fatal("log wait not cancelled")
	}
	require.True(t, old.logSlot == m.router.logSlot)
	called := make(chan struct{}, 1)
	m.router.logLocal(func() { called <- struct{}{} })
	select {
	case <-called:
		t.Fatal("second blocked write admitted")
	default:
	}
}

func TestMultiplexedNotificationRestoredSizeLimit(t *testing.T) {
	id, e := jsonrpc.MakeID("mux-1")
	require.NoError(t, e)
	original, e := jsonrpc.MakeID(strings.Repeat("x", multiplexedNotificationMaxBytes))
	require.NoError(t, e)
	token, e := json.Marshal(original.Raw())
	require.NoError(t, e)
	p := &multiplexedPending{original: original, progressToken: token, warningPending: true, notifications: make(chan *jsonrpc.Request, 8)}
	r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(multiplexedMemoryBudgetBytes), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
	r.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: []byte(`{"progressToken":"mux-1","progress":1}`)})
	r.routeNotification(&jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: []byte(`{"requestId":"mux-1"}`)})
	require.Empty(t, p.notifications)
	require.EqualValues(t, 2, r.notificationDrops)
	p.progressToken = []byte(`"small"`)
	r.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: []byte(`{"progressToken":"mux-1","progress":2}`)})
	require.Len(t, p.notifications, 1)
}

func TestMultiplexedWarningTransientReservation(t *testing.T) {
	b := newMultiplexedMemoryBudget(8)
	c := &multiplexedForwardingConnection{router: &multiplexedRouter{budget: b}}
	require.ErrorIs(t, c.SendResponseTimeoutWarning(context.Background(), []byte("12345")), ErrMultiplexedMemoryBudgetExceeded)
	require.Error(t, c.SendResponseTimeoutWarning(context.Background(), []byte("bad")))
	used, peak, _ := b.snapshot()
	require.Zero(t, used)
	require.EqualValues(t, 6, peak)
}

func TestMultiplexedNotificationExactBoundary(t *testing.T) {
	id, _ := jsonrpc.MakeID("mux-1")
	for _, delta := range []int{-1, 0, 1} {
		original, _ := jsonrpc.MakeID(strings.Repeat("x", multiplexedNotificationMaxBytes-len(`{"requestId":""}`)+delta))
		p := &multiplexedPending{original: original, warningPending: true, notifications: make(chan *jsonrpc.Request, 2)}
		r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(multiplexedMemoryBudgetBytes), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
		n := &jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: []byte(`{"requestId":"mux-1"}`)}
		r.routeNotification(n)
		require.False(t, p.warningPending)
		if delta <= 0 {
			require.Len(t, p.notifications, 1)
			got := <-p.notifications
			require.Len(t, got.Params, multiplexedNotificationMaxBytes+delta)
			r.releaseNotificationLocked(got)
		} else {
			require.Empty(t, p.notifications)
		}
		r.routeNotification(n)
		require.Empty(t, p.notifications)
		used, _, _ := r.budget.snapshot()
		require.Zero(t, used)
	}
}

func TestMultiplexedWarningPhysicalWriteReservation(t *testing.T) {
	for _, fail := range []bool{false, true} {
		ctx, cancel := context.WithCancel(context.Background())
		id, _ := jsonrpc.MakeID("mux-1")
		p := &multiplexedPending{}
		b := newMultiplexedMemoryBudget(1024)
		a, z := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := z.Connect(ctx)
		require.NoError(t, e)
		var writer mcp.Connection = conn
		if fail {
			writer = observationFailedWriter{conn}
		}
		r := &multiplexedRouter{ctx: ctx, cancel: cancel, conn: writer, budget: b, writeSlot: make(chan struct{}, 1), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
		c := &multiplexedForwardingConnection{router: r, id: id, pending: p}
		done := make(chan error, 1)
		go func() { done <- c.SendResponseTimeoutWarning(ctx, []byte("{}")) }()
		if !fail {
			_, e = peer.Read(ctx)
			require.NoError(t, e)
		}
		e = <-done
		if fail {
			require.Error(t, e)
			require.False(t, p.warningPending)
		} else {
			require.NoError(t, e)
			require.True(t, p.warningPending)
		}
		used, peak, _ := b.snapshot()
		require.Zero(t, used)
		require.EqualValues(t, 4, peak)
		cancel()
		conn.Close()
		peer.Close()
	}
}

func TestMultiplexedNotificationTransferExhaustion(t *testing.T) {
	id, _ := jsonrpc.MakeID("mux-1")
	original, _ := jsonrpc.MakeID("<")
	method := "notifications/tunnel/response_timeout_ack"
	lower := int64(len(method) + len(`{"requestId":"<"}`))
	for _, capacity := range []int64{lower - 1, lower, lower + 5} {
		p := &multiplexedPending{original: original, warningPending: true, notifications: make(chan *jsonrpc.Request, 1)}
		r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(capacity), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
		r.routeNotification(&jsonrpc.Request{Method: method, Params: []byte(`{"requestId":"mux-1"}`)})
		require.False(t, p.warningPending)
		if capacity == lower+5 {
			require.Len(t, p.notifications, 1)
			r.releaseNotificationLocked(<-p.notifications)
		} else {
			require.Empty(t, p.notifications)
			require.EqualValues(t, 1, r.notificationDrops)
		}
		used, _, _ := r.budget.snapshot()
		require.Zero(t, used)
	}
}
