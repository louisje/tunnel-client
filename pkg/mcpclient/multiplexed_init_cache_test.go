package mcpclient

import (
	"context"
	"errors"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"github.com/stretchr/testify/require"
)

func TestMultiplexedInitializeCacheStages(t *testing.T) {
	for _, stage := range []string{"identity", "write-failure", "result", "mailbox", "cache-before-mailbox", "retry", "cached-abandonment", "generation"} {
		t.Run(stage, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			ctx = tunnelctx.ContextWithSessionID(ctx, "owner")
			budget := newMultiplexedMemoryBudget(512)
			m := &multiplexedGenerationManager{requireInit: true, budget: budget}
			defer m.Close()
			replace := func(gen uint64, fail bool) mcp.Connection {
				a, b := mcp.NewInMemoryTransports()
				conn, e := a.Connect(ctx)
				require.NoError(t, e)
				peer, e := b.Connect(ctx)
				require.NoError(t, e)
				t.Cleanup(func() { peer.Close() })
				if fail {
					conn = observationFailedWriter{conn}
				}
				require.NoError(t, m.replace(ctx, gen, conn, 4))
				return peer
			}
			peer := replace(1, stage == "write-failure")
			r := m.router
			id, e := jsonrpc.MakeID("init")
			require.NoError(t, e)
			req := &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")}
			used := func() int64 {
				n, _, _ := budget.snapshot()
				r.history.mu.Lock()
				defer r.history.mu.Unlock()
				return n - int64(len(r.history.leases))*multiplexedHistoryEntryBytes
			}
			join := func() {
				select {
				case <-r.done:
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
			}
			state := func() uint8 { r.mu.Lock(); defer r.mu.Unlock(); return r.initState }
			if stage == "identity" {
				fill, ok := budget.tryReserve(512 - multiplexedRequestBytes(ctx, req) - 6)
				require.True(t, ok)
				_, _, e := r.begin(ctx, req)
				require.ErrorIs(t, e, ErrMultiplexedMemoryBudgetExceeded)
				require.Zero(t, state())
				require.EqualValues(t, 512-multiplexedRequestBytes(ctx, req)-6, used())
				require.NoError(t, r.ctx.Err())
				fill.release()
				require.Zero(t, used())
				return
			}
			if stage == "write-failure" {
				_, _, e := r.begin(ctx, req)
				require.ErrorIs(t, e, io.ErrClosedPipe)
				join()
				require.Zero(t, state())
				require.Zero(t, used())
				return
			}
			begin := func() (jsonrpc.ID, *multiplexedPending) {
				type outcome struct {
					key jsonrpc.ID
					p   *multiplexedPending
					err error
				}
				done := make(chan outcome, 1)
				go func() { key, p, e := r.begin(ctx, req); done <- outcome{key, p, e} }()
				msg, e := peer.Read(ctx)
				require.NoError(t, e)
				got := <-done
				require.NoError(t, got.err)
				key, p := got.key, got.p
				require.Equal(t, key, msg.(*jsonrpc.Request).ID)
				return key, p
			}
			key, p := begin()
			require.EqualValues(t, 7+multiplexedRequestBytes(ctx, req), used())
			if stage == "cache-before-mailbox" {
				// Enough for either cache or successful mailbox alone, but not both.
				body := []byte(`"` + strings.Repeat("x", 128) + `"`)
				encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: id, Result: body})
				require.NoError(t, e)
				fill, ok := budget.tryReserve(512 - used() - multiplexedHistoryEntryBytes - int64(len(encoded)))
				require.True(t, ok)
				defer fill.release()
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Result: body}))
				join()
				_, e = r.await(ctx, p)
				require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
				require.Zero(t, state())
				require.Empty(t, r.initResult)
				require.Equal(t, fill.bytes, used())
				return
			}
			if stage == "result" || stage == "mailbox" {
				remaining := int64(1)
				if stage == "mailbox" {
					remaining = 2
				}
				fill, ok := budget.tryReserve(512 - used() - multiplexedHistoryEntryBytes - remaining)
				require.True(t, ok)
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Result: []byte("{}")}))
				join()
				_, e := r.await(ctx, p)
				require.ErrorIs(t, e, ErrMultiplexedResponseUnrepresentable)
				require.Equal(t, fill.bytes, used())
				fill.release()
				require.Zero(t, used())
				require.Zero(t, state())
				return
			}
			if stage == "retry" {
				require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Error: errors.New("child error")}))
				resp, e := r.await(ctx, p)
				require.NoError(t, e)
				require.ErrorContains(t, resp.Error, "child error")
				require.Zero(t, state())
				require.Zero(t, used())
				require.NoError(t, r.ctx.Err())
				key, p = begin()
			}
			require.NoError(t, peer.Write(ctx, &jsonrpc.Response{ID: key, Result: []byte("{}")}))
			resp, e := r.await(ctx, p)
			require.NoError(t, e)
			require.NoError(t, resp.Error)
			require.EqualValues(t, 2, state())
			initialized := make(chan error, 1)
			go func() { initialized <- r.initialized(ctx, &jsonrpc.Request{Method: initializedNotificationMethod}) }()
			msg, e := peer.Read(ctx)
			require.NoError(t, e)
			require.Equal(t, initializedNotificationMethod, msg.(*jsonrpc.Request).Method)
			require.NoError(t, <-initialized)
			require.EqualValues(t, 3, state())
			require.EqualValues(t, 9, used())
			_, cached, e := r.begin(ctx, req)
			require.NoError(t, e)
			require.True(t, cached.cachedInitialize)
			encoded, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: id, Result: []byte("{}")})
			require.NoError(t, e)
			require.EqualValues(t, 9+len(encoded), used())
			if stage == "generation" {
				replace(2, false)
				require.EqualValues(t, len(encoded), used())
				require.Zero(t, state())
				require.Same(t, budget, m.router.budget)
				fill, ok := budget.tryReserve(512 - int64(len(encoded)) - multiplexedHistoryEntryBytes)
				require.True(t, ok)
				_, ok = budget.tryReserve(1)
				require.False(t, ok)
				resp, e = r.await(ctx, cached)
				require.NoError(t, e)
				require.Equal(t, "{}", string(resp.Result))
				require.Equal(t, fill.bytes, used())
				fill.release()
				require.Zero(t, used())
			} else {
				r.discardMailbox(cached)
				require.EqualValues(t, 9, used())
				require.EqualValues(t, 3, state())
				require.NoError(t, r.ctx.Err())
				r.Close()
				require.Zero(t, used())
			}
		})
	}
}
