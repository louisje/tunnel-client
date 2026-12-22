package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"github.com/stretchr/testify/require"
	"sync"
	"testing"
	"time"
)

func TestMultiplexedIntegratedBudget(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
	budget := newMultiplexedMemoryBudget(512)
	m := &multiplexedGenerationManager{requireInit: true, budget: budget}
	defer m.Close()
	replace := func(gen uint64) mcp.Connection {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, conn, 4))
		return peer
	}
	peer := replace(1)
	r := m.router
	used := func() int64 { n, _, _ := budget.snapshot(); return n }
	req := func(id, method string) *jsonrpc.Request {
		key, e := jsonrpc.MakeID(id)
		require.NoError(t, e)
		return &jsonrpc.Request{ID: key, Method: method, Params: []byte("{}")}
	}
	type outcome struct {
		p   *multiplexedPending
		err error
	}
	begin := func(q *jsonrpc.Request) (*multiplexedPending, jsonrpc.ID) {
		done := make(chan outcome, 1)
		go func() { _, p, e := r.begin(ctx, q); done <- outcome{p, e} }()
		wire, e := peer.Read(ctx)
		require.NoError(t, e)
		got := <-done
		require.NoError(t, got.err)
		return got.p, wire.(*jsonrpc.Request).ID
	}
	init := req("init", "initialize")
	p, key := begin(init)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Result: []byte("{}")}))
	_, e := r.await(ctx, p)
	require.NoError(t, e)
	initialized := make(chan error, 1)
	go func() { initialized <- r.initialized(ctx, &jsonrpc.Request{Method: initializedNotificationMethod}) }()
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-initialized)
	require.EqualValues(t, 42, used())
	_, cached, e := r.begin(ctx, init)
	require.NoError(t, e)
	encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: init.ID, Result: []byte("{}")})
	require.NoError(t, e)
	mailbox := int64(len(encoded))
	q := req("direct", "ping")
	pending, key := begin(q)
	direct := multiplexedRequestBytes(ctx, q)
	f := req("forward", "ping")
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	written := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, f); written <- e }()
	wire, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	forward := multiplexedRequestBytes(ctx, f)
	n := &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}
	r.routeNotification(n)
	notification := int64(len(n.Method))
	expected := int64(42+66) + mailbox + direct + forward + notification
	require.Equal(t, expected, used())
	fill, ok := budget.tryReserve(512 - expected)
	require.True(t, ok)
	_, _, e = r.begin(ctx, req("denied", "ping"))
	require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
	r.routeNotification(n)
	require.EqualValues(t, 512, used())
	fill.release()
	// Cancel direct and complete forwarding concurrently, with independent mailboxes.
	var wg sync.WaitGroup
	wg.Add(2)
	go func() { defer wg.Done(); r.retire(key); r.discardMailbox(pending) }()
	go func() {
		defer wg.Done()
		_ = peer.Write(ctx, &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Result: []byte("{}")})
	}()
	wg.Wait()
	_, e = c.Read(ctx)
	require.NoError(t, e)
	require.EqualValues(t, 108+mailbox+notification, used())
	peer = replace(2)
	require.EqualValues(t, 99+mailbox, used())
	require.Same(t, budget, m.router.budget)
	// Old cached mailbox remains charged across replacement.
	r.discardMailbox(cached)
	require.EqualValues(t, 99, used())
	m.Close()
	require.Zero(t, used())
	_, peak, limit := budget.snapshot()
	require.EqualValues(t, 512, peak)
	require.EqualValues(t, 512, limit)
}

func TestMultiplexedIntegratedBudgetShutdown(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
	budget := newMultiplexedMemoryBudget(128)
	m := &multiplexedGenerationManager{budget: budget}
	defer m.Close()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	gate := &directAdmissionWriteGate{Connection: conn, entered: make(chan *jsonrpc.Request, 1), release: make(chan struct{})}
	var once sync.Once
	release := func() { once.Do(func() { close(gate.release) }) }
	defer release()
	require.NoError(t, m.replace(ctx, 1, gate, 4))
	r := m.router
	id, e := jsonrpc.MakeID("old")
	require.NoError(t, e)
	q := &jsonrpc.Request{ID: id, Method: "ping"}
	callCtx, stop := context.WithCancel(ctx)
	defer stop()
	done := make(chan error, 1)
	go func() { _, e := r.call(callCtx, q); done <- e }()
	select {
	case <-gate.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	charge := multiplexedRequestBytes(ctx, q)
	used := func() int64 { n, _, _ := budget.snapshot(); return n }
	require.EqualValues(t, charge+33, used())
	n := &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}
	r.routeNotification(n)
	fill, ok := budget.tryReserve(128 - used())
	require.True(t, ok)
	defer fill.release()
	unknown, e := jsonrpc.MakeID("unknown")
	require.NoError(t, e)
	require.False(t, m.history.reserve("owner", unknown))
	fill.release()
	require.False(t, m.history.reserve("owner", unknown))
	require.True(t, m.history.unambiguous("owner", id))
	x, y := mcp.NewInMemoryTransports()
	next, e := x.Connect(ctx)
	require.NoError(t, e)
	other, e := y.Connect(ctx)
	require.NoError(t, e)
	defer other.Close()
	require.NoError(t, m.replace(ctx, 2, next, 4))
	require.EqualValues(t, charge+33, used())
	require.False(t, m.history.reserve("owner", id))
	require.False(t, m.history.unambiguous("owner", id))
	// New generation admits a request despite sealed history.
	fresh, e := jsonrpc.MakeID("fresh")
	require.NoError(t, e)
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	fq := &jsonrpc.Request{ID: fresh, Method: "ping"}
	written := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, fq); written <- e }()
	_, e = other.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	fc := multiplexedRequestBytes(ctx, fq)
	require.EqualValues(t, charge+33+fc, used())
	var wg sync.WaitGroup
	wg.Add(2)
	go func() { defer wg.Done(); stop() }()
	go func() { defer wg.Done(); m.Close() }()
	wg.Wait()
	require.EqualValues(t, charge+fc, used())
	require.NoError(t, c.Close())
	require.EqualValues(t, charge, used())
	release()
	select {
	case e := <-done:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	require.Zero(t, used())
}

func TestMultiplexedStressSimultaneousOwnership(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
	budget := newMultiplexedMemoryBudget(2048)
	m := &multiplexedGenerationManager{requireInit: true, budget: budget}
	defer m.Close()
	replace := func(gen uint64) mcp.Connection {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, conn, 4))
		return peer
	}
	peer := replace(1)
	shimConn, e := m.Connect(ctx)
	require.NoError(t, e)
	shimID, e := jsonrpc.MakeID("shim")
	require.NoError(t, e)
	shim, e := shimConn.Write(ctx, nil, &jsonrpc.Request{ID: shimID, Method: "tools/call"})
	require.NoError(t, e)
	require.NotNil(t, shim.PreservedError)
	defer shim.PreservedError.Release()
	require.NoError(t, shimConn.Close())
	shimBytes := 2 * int64(len(shim.PreservedError.Payload()))
	peer = replace(2)
	r := m.router
	used := func() int64 { n, _, _ := budget.snapshot(); return n }
	req := func(id, method string) *jsonrpc.Request {
		key, e := jsonrpc.MakeID(id)
		require.NoError(t, e)
		return &jsonrpc.Request{ID: key, Method: method, Params: []byte("{}")}
	}
	type outcome struct {
		p   *multiplexedPending
		err error
	}
	begin := func(q *jsonrpc.Request) (*multiplexedPending, jsonrpc.ID) {
		done := make(chan outcome, 1)
		go func() { _, p, e := r.begin(ctx, q); done <- outcome{p, e} }()
		wire, e := peer.Read(ctx)
		require.NoError(t, e)
		got := <-done
		require.NoError(t, got.err)
		return got.p, wire.(*jsonrpc.Request).ID
	}
	init := req("init", "initialize")
	p, key := begin(init)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Result: []byte("{}")}))
	_, e = r.await(ctx, p)
	require.NoError(t, e)
	initialized := make(chan error, 1)
	go func() { initialized <- r.initialized(ctx, &jsonrpc.Request{Method: initializedNotificationMethod}) }()
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-initialized)
	require.EqualValues(t, 42+shimBytes, used())
	_, cached, e := r.begin(ctx, init)
	require.NoError(t, e)
	encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: init.ID, Result: []byte("{}")})
	require.NoError(t, e)
	mailbox := int64(len(encoded))
	q := req("direct", "ping")
	pending, key := begin(q)
	direct := multiplexedRequestBytes(ctx, q)
	f := req("forward", "ping")
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	written := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, f); written <- e }()
	wire, e := peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	forward := multiplexedRequestBytes(ctx, f)
	n := &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}
	r.routeNotification(n)
	notification := int64(len(n.Method))
	expected := shimBytes + int64(42+66) + mailbox + direct + forward + notification
	require.Equal(t, expected, used())
	fill, ok := budget.tryReserve(2048 - expected)
	require.True(t, ok)
	_, _, e = r.begin(ctx, req("denied", "ping"))
	require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
	r.routeNotification(n)
	require.EqualValues(t, 2048, used())
	fill.release()
	// Cancel direct and complete forwarding concurrently, with independent mailboxes.
	var wg sync.WaitGroup
	wg.Add(2)
	go func() { defer wg.Done(); r.retire(key); r.discardMailbox(pending) }()
	go func() {
		defer wg.Done()
		_ = peer.Write(ctx, &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Result: []byte("{}")})
	}()
	wg.Wait()
	_, e = c.Read(ctx)
	require.NoError(t, e)
	require.EqualValues(t, shimBytes+108+mailbox+notification, used())
	peer = replace(3)
	require.EqualValues(t, shimBytes+99+mailbox, used())
	require.Same(t, budget, m.router.budget)
	// Old cached mailbox remains charged across replacement.
	r.discardMailbox(cached)
	require.EqualValues(t, shimBytes+99, used())
	m.Close()
	require.Equal(t, shimBytes, used())
	shim.PreservedError.Release()
	shim.PreservedError.Release()
	require.Zero(t, used())
	_, peak, limit := budget.snapshot()
	require.EqualValues(t, 2048, peak)
	require.EqualValues(t, 2048, limit)
}
