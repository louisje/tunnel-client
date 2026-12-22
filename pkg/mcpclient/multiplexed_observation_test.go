package mcpclient

import (
	"context"
	"io"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
)

func TestMultiplexedObservationGeneration(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	o, g := newObservationFixture(t)
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	m := &multiplexedGenerationManager{observation: o, observationGeneration: g}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	r := m.router
	type result struct {
		id  jsonrpc.ID
		p   *multiplexedPending
		err error
	}
	begin := func(method string) (result, *jsonrpc.Request) {
		ch := make(chan result, 1)
		go func() { id, p, e := r.begin(ctx, observationRequest(t, method, "")); ch <- result{id, p, e} }()
		msg, e := peer.Read(ctx)
		require.NoError(t, e)
		v := <-ch
		require.NoError(t, v.err)
		return v, msg.(*jsonrpc.Request)
	}
	reply := func(v result, req *jsonrpc.Request, body string) {
		require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: req.ID, Result: []byte(body)}))
		select {
		case <-v.p.result:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
	}
	v, q := begin("initialize")
	reply(v, q, observedInitializeFixture)
	require.True(t, observationDetails(o).Initialize.OK)
	v1, q1 := begin("tools/list")
	v2, q2 := begin("tools/list")
	reply(v2, q2, `{"tools":[{"name":"new"}]}`)
	reply(v1, q1, `{"tools":[{"name":"old"}]}`)
	require.Equal(t, []string{"new"}, observationDetails(o).ToolsList.ToolNames)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Request{Method: "notifications/tools/list_changed"}))
	require.Eventually(t, func() bool { return !observationDetails(o).ToolsList.Complete }, time.Second, 10*time.Millisecond)
	v, q = begin("tools/list")
	r.retire(v.id)
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: q.ID, Result: []byte(`{"tools":[{"name":"late"}]}`)}))
	v, q = begin("ping")
	reply(v, q, "{}")
	require.False(t, observationDetails(o).ToolsList.Complete)
	v, q = begin("initialize")
	next := o.beginChild()
	o.childStarted(next)
	reply(v, q, observedInitializeFixture)
	require.False(t, observationDetails(o).Initialize.OK)
}

type observationFailedWriter struct{ mcp.Connection }

func (w observationFailedWriter) Write(context.Context, jsonrpc.Message) error {
	return io.ErrClosedPipe
}

func TestMultiplexedObservationWriteFailure(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	o, g := newObservationFixture(t)
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	require.NoError(t, err)
	peer, err := b.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	m := &multiplexedGenerationManager{observation: o, observationGeneration: g}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, observationFailedWriter{conn}, 4))
	_, _, err = m.router.begin(ctx, observationRequest(t, "initialize", ""))
	require.Error(t, err)
	require.False(t, observationDetails(o).Initialize.OK)
	require.Equal(t, "failed", o.Snapshot(time.Now()).State)
	require.Error(t, m.router.ctx.Err())
}

func TestMultiplexedContractObservationDelivery(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	o, g := newObservationFixture(t)
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	budget := newMultiplexedMemoryBudget(4096)
	m := &multiplexedGenerationManager{requireInit: true, budget: budget, observation: o, observationGeneration: g}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	r := m.router
	type outcome struct {
		p *multiplexedPending
		e error
	}
	done := make(chan outcome, 1)
	go func() { _, p, e := r.begin(ctx, observationRequest(t, "initialize", "")); done <- outcome{p, e} }()
	q, e := peer.Read(ctx)
	require.NoError(t, e)
	v := <-done
	require.NoError(t, v.e)
	used, _, limit := budget.snapshot()
	filler, ok := budget.tryReserve(limit - used)
	require.True(t, ok)
	defer filler.release()
	require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: q.(*jsonrpc.Request).ID, Result: []byte(observedInitializeFixture)}))
	_, e = r.await(ctx, v.p)
	require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
	require.True(t, observationDetails(o).Initialize.OK)
	<-r.done
	require.True(t, r.retired.Load())
	require.Empty(t, r.initResult)
	filler.release()
	m.Close()
	used, _, _ = budget.snapshot()
	require.Zero(t, used)
}
