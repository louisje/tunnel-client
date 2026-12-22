package mcpclient

import (
	"context"
	"fmt"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
	"io"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestMultiplexedMemoryBudgetReservation(t *testing.T) {
	b := newMultiplexedMemoryBudget(64)
	a, ok := b.tryReserve(48)
	require.True(t, ok)
	_, ok = b.tryReserve(17)
	require.False(t, ok)
	_, ok = b.tryReserve(-1)
	require.False(t, ok)
	c, ok := b.tryReserve(16)
	require.True(t, ok)
	var wg sync.WaitGroup
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); a.release() }()
	}
	wg.Wait()
	used, peak, limit := b.snapshot()
	require.EqualValues(t, 16, used)
	require.EqualValues(t, 64, peak)
	require.EqualValues(t, 64, limit)
	c.release()
	used, _, _ = b.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedMemoryBudgetGenerationSharing(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(64)}
	defer m.Close()
	connect := func(gen uint64) {
		a, b := mcp.NewInMemoryTransports()
		c, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, c, 2))
	}
	connect(1)
	old := m.router
	lease, ok := old.budget.tryReserve(64)
	require.True(t, ok)
	defer lease.release()
	connect(2)
	require.Same(t, old.budget, m.router.budget)
	_, ok = m.router.budget.tryReserve(1)
	require.False(t, ok)
	lease.release()
	next, ok := m.router.budget.tryReserve(64)
	require.True(t, ok)
	next.release()
}

func TestMultiplexedMemoryBudgetAdmissionLifecycle(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(128)}
	defer m.Close()
	replace := func(gen uint64) mcp.Connection {
		a, b := mcp.NewInMemoryTransports()
		c, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, c, 2))
		return peer
	}
	peer := replace(1)
	id, e := jsonrpc.MakeID("1234")
	require.NoError(t, e)
	req := &jsonrpc.Request{ID: id, Method: "ping"}
	owner, stop := context.WithCancel(ctx)
	defer stop()
	c, e := m.Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	_, e = c.Write(ctx, nil, req)
	require.NoError(t, e)
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
	require.Eventually(t, func() bool { u, _, _ := m.budget.snapshot(); return u > 8 }, time.Second, time.Millisecond)
	used, _, _ := m.budget.snapshot()
	filler, ok := m.budget.tryReserve(128 - used)
	require.True(t, ok)
	peer = replace(2)
	reject, e := m.Connect(ctx)
	require.NoError(t, e)
	_, e = reject.Write(ctx, nil, req)
	require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
	require.NoError(t, reject.Close())
	filler.release()
	msg, e = c.Read(ctx)
	require.NoError(t, e)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	used, _, _ = m.budget.snapshot()
	require.Zero(t, used)
	require.NoError(t, c.Close())
	next, e := m.Connect(owner)
	require.NoError(t, e)
	defer next.Close()
	_, e = next.Write(ctx, nil, req)
	require.NoError(t, e)
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	stop()
	require.Eventually(t, func() bool { u, _, _ := m.budget.snapshot(); return u == 0 }, time.Second, time.Millisecond)
}

func TestMultiplexedMemoryBudgetWriteClose(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	blocked := &muxBlockedWriteConnection{Connection: conn, entered: make(chan struct{})}
	r := newMultiplexedRouter(ctx, blocked, 2)
	defer r.Close()
	c, e := (&multiplexedForwardingTransport{router: r}).Connect(ctx)
	require.NoError(t, e)
	id, e := jsonrpc.MakeID("1234")
	require.NoError(t, e)
	done := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"}); done <- e }()
	<-blocked.entered
	used, _, _ := r.budget.snapshot()
	require.EqualValues(t, 8, used)
	require.NoError(t, c.Close())
	require.Error(t, <-done)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedMemoryBudgetResponseMailbox(t *testing.T) {
	for _, limit := range []int64{0, 256, 4096} {
		t.Run(fmt.Sprint(limit), func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(limit)}
			id, e := jsonrpc.MakeID("original")
			require.NoError(t, e)
			p := &multiplexedPending{original: id, result: make(chan *jsonrpc.Response, 1)}
			response := &jsonrpc.Response{ID: id, Result: []byte("\"" + strings.Repeat("x", 1024) + "\"")}
			r.mu.Lock()
			r.enqueueResponseLocked(p, response)
			r.mu.Unlock()
			used, _, _ := r.budget.snapshot()
			if limit == 0 {
				require.Zero(t, used)
			} else {
				require.Positive(t, used)
			}
			got, e := r.await(ctx, p)
			if limit == 0 {
				require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
			} else {
				require.NoError(t, e)
				require.Equal(t, id, got.ID)
				if limit == 256 {
					require.ErrorContains(t, got.Error, "memory budget")
				} else {
					require.Equal(t, response.Result, got.Result)
				}
				encoded, e := jsonrpc.EncodeMessage(got)
				require.NoError(t, e)
				require.EqualValues(t, len(encoded), used)
			}
			used, _, _ = r.budget.snapshot()
			require.Zero(t, used)
			r.discardMailbox(p)
		})
	}
}
func TestMultiplexedMemoryBudgetCancelledAwait(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(1024)}
	id, e := jsonrpc.MakeID("cancel")
	require.NoError(t, e)
	p := &multiplexedPending{original: id, result: make(chan *jsonrpc.Response, 1)}
	_, e = r.await(ctx, p)
	require.ErrorIs(t, e, context.Canceled)
	r.mu.Lock()
	r.enqueueResponseLocked(p, &jsonrpc.Response{ID: id, Result: []byte("{}")})
	r.mu.Unlock()
	used, _, _ := r.budget.snapshot()
	require.Zero(t, used)
	require.Empty(t, p.result)
}

func TestMultiplexedMemoryBudgetBufferedClose(t *testing.T) {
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
	for _, raceRead := range []bool{false, true} {
		c, e := (&multiplexedForwardingTransport{router: r}).Connect(ctx)
		require.NoError(t, e)
		id, e := jsonrpc.MakeID("1234")
		require.NoError(t, e)
		_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping"})
		require.NoError(t, e)
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
		require.Eventually(t, func() bool { u, _, _ := r.budget.snapshot(); return u > 8 }, time.Second, time.Millisecond)
		done := make(chan struct{})
		if raceRead {
			go func() { defer close(done); c.Read(ctx) }()
		} else {
			close(done)
		}
		require.NoError(t, c.Close())
		<-done
		used, _, _ := r.budget.snapshot()
		require.Zero(t, used)
	}
}
func TestMultiplexedMemoryBudgetInitializeExhaustion(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true, budget: newMultiplexedMemoryBudget(256)}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 2))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("init")
	require.NoError(t, e)
	written := make(chan error, 1)
	go func() {
		_, err := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
		written <- err
	}()
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("\"" + strings.Repeat("x", 1024) + "\"")}))
	r := c.(*multiplexedForwardingConnection).router
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	got, e := c.Read(ctx)
	require.NoError(t, e)
	require.ErrorContains(t, got.(*jsonrpc.Response).Error, "memory budget")
	r.mu.Lock()
	state := r.initState
	cached := len(r.initResult)
	r.mu.Unlock()
	require.Zero(t, state)
	require.Zero(t, cached)
	used, _, _ := m.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedMemoryBudgetNotificationQueue(t *testing.T) {
	n := &jsonrpc.Request{Method: "notifications/progress", Params: []byte("{}")}
	size := int64(len(n.Method) + len(n.Params))
	r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(size), idle: make(chan *jsonrpc.Request, 2)}
	p := &multiplexedPending{notifications: make(chan *jsonrpc.Request, 1)}
	r.mu.Lock()
	r.enqueueNotificationLocked(p.notifications, n)
	r.enqueueNotificationLocked(p.notifications, &jsonrpc.Request{Method: n.Method})
	r.enqueueNotificationLocked(r.idle, &jsonrpc.Request{Method: "x"})
	r.mu.Unlock()
	used, peak, _ := r.budget.snapshot()
	require.Equal(t, size, used)
	require.Equal(t, size, peak)
	require.EqualValues(t, 2, r.notificationDrops)
	require.Same(t, n, <-p.notifications)
	r.releaseNotification(n)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	r.mu.Lock()
	r.enqueueNotificationLocked(p.notifications, n)
	r.mu.Unlock()
	r.discardMailbox(p)
	r.discardMailbox(p)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	r.mu.Lock()
	r.enqueueNotificationLocked(r.idle, &jsonrpc.Request{Method: "idle"})
	r.mu.Unlock()
	r.drainIdle()
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	require.Empty(t, r.notificationLeases)
}

func TestMultiplexedMemoryBudgetRestoredNotification(t *testing.T) {
	id, e := jsonrpc.MakeID("mux-1")
	require.NoError(t, e)
	original, e := jsonrpc.MakeID("original")
	require.NoError(t, e)
	p := &multiplexedPending{original: original, progressToken: []byte(`"restored-token"`), warningPending: true, notifications: make(chan *jsonrpc.Request, 8)}
	method := "notifications/progress"
	restored := `{"progress":1,"progressToken":"restored-token"}`
	size := int64(len(method) + len(restored))
	r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(size), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
	r.routeNotification(&jsonrpc.Request{Method: method, Params: []byte(`{"progressToken":"mux-1","progress":1}`)})
	used, _, _ := r.budget.snapshot()
	require.Equal(t, size, used)
	ack := &jsonrpc.Request{Method: "notifications/tunnel/response_timeout_ack", Params: []byte(`{"requestId":"mux-1"}`)}
	r.routeNotification(ack)
	require.False(t, p.warningPending)
	require.EqualValues(t, 1, r.notificationDrops)
	n := <-p.notifications
	require.Equal(t, restored, string(n.Params))
	r.releaseNotification(n)
	r.routeNotification(ack)
	require.EqualValues(t, 2, r.notificationDrops)
	used, _, _ = r.budget.snapshot()
	require.Zero(t, used)
	require.Empty(t, r.notificationLeases)
}

func TestMultiplexedMemoryBudgetNotificationGeneration(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(1024)}
	defer m.Close()
	replace := func(gen uint64) mcp.Connection {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, conn, 2))
		return peer
	}
	peer := replace(1)
	old := m.router
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("original")
	require.NoError(t, e)
	_, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "ping", Params: []byte(`{"_meta":{"progressToken":"original"}}`)})
	require.NoError(t, e)
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	physical := msg.(*jsonrpc.Request).ID.Raw()
	payload := []byte(fmt.Sprintf(`{"progressToken":%q,"progress":1}`, physical))
	old.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: payload})
	old.routeNotification(&jsonrpc.Request{Method: "notifications/terminal-toolkit/test"})
	old.mu.Lock()
	require.Len(t, old.notificationLeases, 2)
	old.mu.Unlock()
	replace(2)
	old.mu.Lock()
	require.Len(t, old.notificationLeases, 1)
	old.mu.Unlock()
	done := make(chan struct{})
	go func() { defer close(done); c.Read(ctx) }()
	require.NoError(t, c.Close())
	<-done
	used, _, _ := m.budget.snapshot()
	require.Zero(t, used)
	old.mu.Lock()
	require.Empty(t, old.notificationLeases)
	old.mu.Unlock()
}

func TestMultiplexedMemoryBudgetNotificationCancellation(t *testing.T) {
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
	owner, stop := context.WithCancel(ctx)
	defer stop()
	c, e := (&multiplexedForwardingTransport{router: r}).Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("original")
	require.NoError(t, e)
	_, e = c.Write(owner, nil, &jsonrpc.Request{ID: id, Method: "ping", Params: []byte(`{"_meta":{"progressToken":"original"}}`)})
	require.NoError(t, e)
	msg, e := peer.Read(ctx)
	require.NoError(t, e)
	physical := msg.(*jsonrpc.Request).ID.Raw()
	r.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: []byte(fmt.Sprintf(`{"progressToken":%q,"progress":1}`, physical))})
	r.mu.Lock()
	require.Len(t, r.notificationLeases, 1)
	r.mu.Unlock()
	stop()
	require.Eventually(t, func() bool { used, _, _ := r.budget.snapshot(); return used == 0 }, time.Second, time.Millisecond)
	r.mu.Lock()
	require.Empty(t, r.notificationLeases)
	r.mu.Unlock()
}

func TestMultiplexedMemoryBudgetInitializeCancellation(t *testing.T) {
	for _, stage := range []string{"write", "pending", "buffered", "identity"} {
		t.Run(stage, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			m := &multiplexedGenerationManager{requireInit: true, budget: newMultiplexedMemoryBudget(1024)}
			defer m.Close()
			require.NoError(t, m.replace(ctx, 1, conn, 2))
			owner, stop := context.WithCancel(ctx)
			defer stop()
			c, e := m.Connect(owner)
			require.NoError(t, e)
			defer c.Close()
			r := c.(*multiplexedForwardingConnection).router
			id, e := jsonrpc.MakeID("init")
			require.NoError(t, e)
			req := &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")}
			if stage == "identity" {
				filler, ok := m.budget.tryReserve(1024 - 18)
				require.True(t, ok)
				defer filler.release()
				_, e = c.Write(owner, nil, req)
				require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
				r.mu.Lock()
				require.Zero(t, r.initState)
				r.mu.Unlock()
				require.NoError(t, c.Close())
				u, _, _ := m.budget.snapshot()
				require.EqualValues(t, 1006, u)
				return
			}
			written := make(chan error, 1)
			go func() { _, e := c.Write(owner, nil, req); written <- e }()
			if stage == "write" {
				require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return r.initState == 1 }, time.Second, time.Millisecond)
				stop()
				require.Error(t, <-written)
			} else {
				msg, e := peer.Read(ctx)
				require.NoError(t, e)
				require.NoError(t, <-written)
				if stage == "buffered" {
					require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: msg.(*jsonrpc.Request).ID, Result: []byte("{}")}))
					require.Eventually(t, func() bool { r.mu.Lock(); defer r.mu.Unlock(); return r.initState == 2 }, time.Second, time.Millisecond)
				}
				stop()
			}
			require.NoError(t, c.Close())
			select {
			case <-r.done:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			u, _, _ := m.budget.snapshot()
			require.Zero(t, u)
			r.mu.Lock()
			defer r.mu.Unlock()
			require.Zero(t, r.initState)
			require.Nil(t, r.initIdentityLease)
			require.Nil(t, r.initResultLease)
		})
	}
}

func TestMultiplexedDirectAdmissionLifecycle(t *testing.T) {
	for _, stage := range []string{"exhaustion", "response", "cancel", "retire", "write-failure"} {
		t.Run(stage, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			if stage == "write-failure" {
				conn = observationFailedWriter{conn}
			}
			r := newMultiplexedRouter(ctx, conn, 2)
			defer r.Close()
			id, e := jsonrpc.MakeID("1234")
			require.NoError(t, e)
			req := &jsonrpc.Request{ID: id, Method: "ping"}
			used := func() int64 { n, _, _ := r.budget.snapshot(); return n }
			if stage == "exhaustion" {
				fill, ok := r.budget.tryReserve(multiplexedMemoryBudgetBytes - 7)
				require.True(t, ok)
				defer fill.release()
				_, _, e := r.begin(ctx, req)
				require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
				r.mu.Lock()
				require.Zero(t, r.next)
				require.Empty(t, r.pending)
				r.mu.Unlock()
				return
			}
			if stage == "write-failure" {
				_, _, e := r.begin(ctx, req)
				require.ErrorIs(t, e, io.ErrClosedPipe)
				require.Zero(t, used())
				return
			}
			type outcome struct {
				key jsonrpc.ID
				p   *multiplexedPending
				err error
			}
			done := make(chan outcome, 1)
			go func() { key, p, e := r.begin(ctx, req); done <- outcome{key, p, e} }()
			wire, e := peer.Read(ctx)
			require.NoError(t, e)
			got := <-done
			require.NoError(t, got.err)
			require.Equal(t, got.key, wire.(*jsonrpc.Request).ID)
			require.EqualValues(t, 8, used())
			switch stage {
			case "response":
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: got.key, Result: []byte("{}")}))
				_, e = r.await(ctx, got.p)
				require.NoError(t, e)
			case "cancel":
				c, stop := context.WithCancel(ctx)
				stop()
				_, e = r.await(c, got.p)
				require.ErrorIs(t, e, context.Canceled)
				r.retire(got.key)
			case "retire":
				r.Close()
			}
			require.Zero(t, used())
		})
	}
}

// Gate the return of Write independently of physical connection retirement.
type directAdmissionWriteGate struct {
	mcp.Connection
	entered chan *jsonrpc.Request
	release chan struct{}
}

func (g *directAdmissionWriteGate) Write(ctx context.Context, msg jsonrpc.Message) error {
	g.entered <- msg.(*jsonrpc.Request)
	<-g.release
	return ctx.Err()
}

func TestMultiplexedDirectAdmissionWriteGate(t *testing.T) {
	for _, stage := range []string{"retire", "early-response", "replacement", "forwarding"} {
		t.Run(stage, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			gate := &directAdmissionWriteGate{Connection: conn, entered: make(chan *jsonrpc.Request, 1), release: make(chan struct{})}
			var once sync.Once
			release := func() { once.Do(func() { close(gate.release) }) }
			m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(256)}
			defer m.Close()
			defer release()
			require.NoError(t, m.replace(ctx, 1, gate, 2))
			r := m.router
			id, e := jsonrpc.MakeID("1234")
			require.NoError(t, e)
			req := &jsonrpc.Request{ID: id, Method: "ping"}
			used := func() int64 { n, _, _ := m.budget.snapshot(); return n }
			type outcome struct {
				p   *multiplexedPending
				err error
			}
			done := make(chan outcome, 1)
			var c ForwardingConnection
			if stage == "forwarding" {
				c, e = m.Connect(ctx)
				require.NoError(t, e)
				defer c.Close()
				go func() { _, e := c.Write(ctx, nil, req); done <- outcome{err: e} }()
			} else {
				go func() { _, p, e := r.begin(ctx, req); done <- outcome{p, e} }()
			}
			var wire *jsonrpc.Request
			select {
			case wire = <-gate.entered:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			require.EqualValues(t, 8, used())
			switch stage {
			case "retire":
				r.retire(wire.ID)
				require.EqualValues(t, 8, used())
			case "replacement":
				x, y := mcp.NewInMemoryTransports()
				next, e := x.Connect(ctx)
				require.NoError(t, e)
				other, e := y.Connect(ctx)
				require.NoError(t, e)
				defer other.Close()
				require.NoError(t, m.replace(ctx, 2, next, 2))
				require.EqualValues(t, 8, used())
				fill, ok := m.budget.tryReserve(248)
				require.True(t, ok)
				_, ok = m.budget.tryReserve(1)
				require.False(t, ok)
				fill.release()
			case "early-response", "forwarding":
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire.ID, Result: []byte("{}")}))
				encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: id, Result: []byte("{}")})
				require.NoError(t, e)
				require.Eventually(t, func() bool { return used() == int64(8+len(encoded)) }, time.Second, time.Millisecond)
			}
			release()
			var got outcome
			select {
			case got = <-done:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			switch stage {
			case "replacement":
				require.Error(t, got.err)
			case "retire":
				require.NoError(t, got.err)
				r.discardMailbox(got.p)
			case "early-response":
				require.NoError(t, got.err)
				_, e = r.await(ctx, got.p)
				require.NoError(t, e)
			case "forwarding":
				require.NoError(t, got.err)
				_, e = c.Read(ctx)
				require.NoError(t, e)
			}
			require.Zero(t, used())
		})
	}
}

func TestMultiplexedTransientLeaseTransfer(t *testing.T) {
	b := newMultiplexedMemoryBudget(10)
	a, ok := b.tryReserve(4)
	require.True(t, ok)
	other, ok := b.tryReserve(5)
	require.True(t, ok)
	require.False(t, a.resizeBeforeTransfer(6))
	require.True(t, a.resizeBeforeTransfer(5))
	used, peak, _ := b.snapshot()
	require.EqualValues(t, 10, used)
	require.EqualValues(t, 10, peak)
	require.True(t, a.resizeBeforeTransfer(2))
	a.release()
	a.release()
	other.release()
	used, _, _ = b.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedShimOwnershipAcrossRetirement(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{requireInit: true}
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	id, _ := jsonrpc.MakeID("shim")
	result, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/call"})
	require.NoError(t, e)
	preserved := result.PreservedError
	require.NotNil(t, preserved)
	defer preserved.Release()
	payload := preserved.Payload()
	done := make(chan struct{})
	go func() { defer close(done); m.Close() }()
	require.NoError(t, c.Close())
	<-done
	used, _, _ := m.budget.snapshot()
	require.EqualValues(t, 2*len(payload), used)
	preserved.Release()
	preserved.Release()
	used, _, _ = m.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedShimOwnershipReplacement(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	m := &multiplexedGenerationManager{requireInit: true, budget: newMultiplexedMemoryBudget(1024)}
	defer m.Close()
	replace := func(g uint64) {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, g, conn, 4))
	}
	replace(1)
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	id, _ := jsonrpc.MakeID("shim")
	req := &jsonrpc.Request{ID: id, Method: "tools/call"}
	result, e := c.Write(ctx, nil, req)
	require.NoError(t, e)
	preserved := result.PreservedError
	require.NotNil(t, preserved)
	defer preserved.Release()
	size := int64(2 * len(preserved.Payload()))
	require.NoError(t, c.Close())
	replace(2)
	used, _, _ := m.budget.snapshot()
	require.Equal(t, size, used)
	filler, ok := m.budget.tryReserve(1024 - size - 64)
	require.True(t, ok)
	second, e := m.Connect(ctx)
	require.NoError(t, e)
	result, e = second.Write(ctx, nil, req)
	require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
	require.Nil(t, result.PreservedError)
	require.NoError(t, second.Close())
	filler.release()
	preserved.Release()
	used, _, _ = m.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedMailboxErrorPrecedence(t *testing.T) {
	id, _ := jsonrpc.MakeID("original")
	for _, tc := range []struct {
		name     string
		capacity int64
		result   string
		want     error
	}{
		{"provable-size", 1024, strings.Repeat("x", multiplexedResponseLimit+1), errMultiplexedMailboxSize},
		{"budget-before-validation", 256, strings.Repeat("x", 512), ErrMultiplexedMemoryBudgetExceeded},
		{"invalid-encoding", 1024, "invalid", errMultiplexedMailboxSize},
		{"fallback-exhaustion", 1, "{}", nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(tc.capacity)}
			p := &multiplexedPending{original: id, result: make(chan *jsonrpc.Response, 1)}
			got := r.enqueueResponseLocked(p, &jsonrpc.Response{ID: id, Result: []byte(tc.result)})
			require.Same(t, got, <-p.result)
			if tc.want == nil {
				require.Nil(t, got)
			} else {
				require.NotNil(t, got)
				require.ErrorIs(t, got.Error, tc.want)
			}
			p.responseLease.release()
			used, _, _ := r.budget.snapshot()
			require.Zero(t, used)
		})
	}
}

func TestMultiplexedResourceCanceledBufferedLease(t *testing.T) {
	budget := newMultiplexedMemoryBudget(1024)
	r := &multiplexedRouter{budget: budget, done: make(chan struct{})}
	id, _ := jsonrpc.MakeID("buffered")
	p := &multiplexedPending{original: id, result: make(chan *jsonrpc.Response, 1)}
	r.mu.Lock()
	delivered := r.enqueueResponseLocked(p, &jsonrpc.Response{ID: id, Result: []byte("{}")})
	r.mu.Unlock()
	require.NotNil(t, delivered)
	used, _, _ := budget.snapshot()
	require.Positive(t, used)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	got, e := r.await(ctx, p)
	require.ErrorIs(t, e, context.Canceled)
	require.Nil(t, got)
	used, _, _ = budget.snapshot()
	require.Zero(t, used)
	r.discardMailbox(p)
	used, _, _ = budget.snapshot()
	require.Zero(t, used)
}
