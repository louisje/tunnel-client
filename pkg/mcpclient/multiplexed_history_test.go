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

func TestMultiplexedHistoryBounded(t *testing.T) {
	h := newMultiplexedHistory(3)
	id, e := jsonrpc.MakeID("100")
	require.NoError(t, e)
	msg, e := jsonrpc.DecodeMessage([]byte(`{"jsonrpc":"2.0","id":100,"method":"ping"}`))
	require.NoError(t, e)
	numeric := msg.(*jsonrpc.Request).ID
	require.True(t, h.reserve("A", id))
	require.True(t, h.reserve("B", id))
	require.True(t, h.reserve("A", numeric))
	require.False(t, h.reserve("A", id))
	require.False(t, h.unambiguous("A", id))
	require.True(t, h.unambiguous("B", id))
	require.True(t, h.unambiguous("A", numeric))
	require.False(t, h.reserve("C", id))
	require.False(t, h.unambiguous("C", id))
	require.False(t, h.reserve("", id))
	require.Len(t, h.seen, 3)
}

func TestMultiplexedHistoryAcrossGeneration(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{history: newMultiplexedHistory(3)}
	defer m.Close()
	id, e := jsonrpc.MakeID("same")
	require.NoError(t, e)
	owner := tunnelctx.ContextWithSessionID(ctx, "A")
	for gen := uint64(1); gen <= 2; gen++ {
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		defer peer.Close()
		require.NoError(t, m.replace(ctx, gen, conn, 4))
		c, e := m.Connect(owner)
		require.NoError(t, e)
		defer c.Close()
		done := make(chan error, 1)
		go func() { _, e := c.Write(owner, nil, &jsonrpc.Request{ID: id, Method: "ping"}); done <- e }()
		wire, e := peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		if gen == 2 {
			control, e := m.ConnectCancellationNotification(owner)
			require.NoError(t, e)
			defer control.Close()
			_, e = control.Write(owner, nil, &jsonrpc.Request{Method: "notifications/cancelled", Params: []byte(`{"requestId":"same"}`)})
			require.ErrorContains(t, e, "reused or untracked")
		}
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Result: []byte("{}")}))
		_, e = c.Read(ctx)
		require.NoError(t, e)
		if gen == 2 {
			fresh, e := jsonrpc.MakeID("fresh")
			require.NoError(t, e)
			next, e := m.Connect(owner)
			require.NoError(t, e)
			defer next.Close()
			go func() { _, e := next.Write(owner, nil, &jsonrpc.Request{ID: fresh, Method: "ping"}); done <- e }()
			wire, e := peer.Read(ctx)
			require.NoError(t, e)
			require.NoError(t, <-done)
			control, e := m.ConnectCancellationNotification(owner)
			require.NoError(t, e)
			defer control.Close()
			go func() {
				_, e := control.Write(owner, nil, &jsonrpc.Request{Method: "notifications/cancelled", Params: []byte(`{"requestId":"fresh"}`)})
				done <- e
			}()
			n, e := peer.Read(ctx)
			require.NoError(t, e)
			require.NoError(t, <-done)
			require.Equal(t, "notifications/cancelled", n.(*jsonrpc.Request).Method)
			require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Result: []byte("{}")}))
			_, e = next.Read(ctx)
			require.NoError(t, e)
		}
	}
}

// Fresh managers model a Tunnel Client restart with no retained history.
func TestMultiplexedUnverifiedCancellationAcrossProcessRestart(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	owner := tunnelctx.ContextWithSessionID(ctx, "A")
	id, err := jsonrpc.MakeID("same")
	require.NoError(t, err)
	for i := 0; i < 2; i++ {
		m := &multiplexedGenerationManager{rejectExternalCancellation: true}
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		require.NoError(t, m.replace(ctx, 1, conn, 4))
		c, e := m.Connect(owner)
		require.NoError(t, e)
		done := make(chan error, 1)
		go func() { _, e := c.Write(owner, nil, &jsonrpc.Request{ID: id, Method: "ping"}); done <- e }()
		wire, e := peer.Read(ctx)
		require.NoError(t, e)
		require.NoError(t, <-done)
		for _, session := range []context.Context{owner, tunnelctx.ContextWithSessionID(ctx, "B"), ctx} {
			control, e := m.Connect(session)
			require.NoError(t, e)
			_, e = control.Write(session, nil, &jsonrpc.Request{Method: "notifications/cancelled", Params: []byte(`{"requestId":"same"}`)})
			require.ErrorIs(t, e, errUnverifiedCancellationIdentity)
			control.Close()
		}
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Result: []byte("{}")}))
		_, e = c.Read(ctx)
		require.NoError(t, e)
		c.Close()
		m.Close()
		peer.Close()
	}
}

func TestMultiplexedHistoryBudgetSeal(t *testing.T) {
	b := newMultiplexedMemoryBudget(2 * multiplexedHistoryEntryBytes)
	h := newMultiplexedHistory(10)
	h.budget = b
	defer h.Close()
	a, e := jsonrpc.MakeID("a")
	require.NoError(t, e)
	c, e := jsonrpc.MakeID("c")
	require.NoError(t, e)
	require.True(t, h.reserve("owner", a))
	filler, ok := b.tryReserve(multiplexedHistoryEntryBytes)
	require.True(t, ok)
	require.False(t, h.reserve("owner", c))
	require.True(t, h.unambiguous("owner", a))
	filler.release()
	require.False(t, h.reserve("owner", c))
	require.False(t, h.unambiguous("owner", c))
	require.False(t, h.reserve("owner", a))
	require.False(t, h.unambiguous("owner", a))
	used, _, _ := b.snapshot()
	require.Equal(t, multiplexedHistoryEntryBytes, used)
	h.Close()
	h.Close()
	used, _, _ = b.snapshot()
	require.Zero(t, used)
	require.False(t, h.reserve("owner", a))
}

func TestMultiplexedHistoryBudgetManager(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	b := newMultiplexedMemoryBudget(128)
	m := &multiplexedGenerationManager{budget: b}
	defer m.Close()
	replace := func(gen uint64) {
		a, z := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := z.Connect(ctx)
		require.NoError(t, e)
		t.Cleanup(func() { peer.Close() })
		require.NoError(t, m.replace(ctx, gen, conn, 2))
	}
	replace(1)
	h := m.history
	id, e := jsonrpc.MakeID("same")
	require.NoError(t, e)
	require.True(t, h.reserve("owner", id))
	m.childLost(1)
	used, _, _ := b.snapshot()
	require.Equal(t, multiplexedHistoryEntryBytes, used)
	replace(2)
	require.Same(t, h, m.router.history)
	require.False(t, h.reserve("owner", id))
	used, _, _ = b.snapshot()
	require.Equal(t, multiplexedHistoryEntryBytes, used)
	m.Close()
	used, _, _ = b.snapshot()
	require.Zero(t, used)
	require.False(t, h.unambiguous("owner", id))
}

func TestMultiplexedHistoryBudgetConcurrent(t *testing.T) {
	b := newMultiplexedMemoryBudget(33)
	h := newMultiplexedHistory(10)
	h.budget = b
	id, e := jsonrpc.MakeID("same")
	require.NoError(t, e)
	var wg sync.WaitGroup
	results := make(chan bool, 32)
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); results <- h.reserve("owner", id) }()
	}
	wg.Wait()
	close(results)
	admitted := 0
	for ok := range results {
		if ok {
			admitted++
		}
	}
	require.Equal(t, 1, admitted)
	require.False(t, h.unambiguous("owner", id))
	used, _, _ := b.snapshot()
	require.EqualValues(t, 33, used)
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); h.Close(); h.reserve("owner", id) }()
	}
	wg.Wait()
	used, _, _ = b.snapshot()
	require.Zero(t, used)
}
