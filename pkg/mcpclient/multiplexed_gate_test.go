package mcpclient

import (
	"bufio"
	"context"
	"io"
	"log/slog"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/stretchr/testify/require"
	"go.uber.org/fx"
)

func TestRealFxGateChild(t *testing.T) {
	if len(os.Args) != 4 || os.Args[3] != "gate-child" {
		return
	}
	scanner := bufio.NewScanner(os.Stdin)
	n := 0
	var held *jsonrpc.Request
	for scanner.Scan() {
		msg, e := jsonrpc.DecodeMessage(scanner.Bytes())
		if e != nil {
			os.Exit(2)
		}
		req := msg.(*jsonrpc.Request)
		n++
		if strings.Contains(string(req.Params), "gate/hold") {
			held = req
			continue
		}
		if strings.Contains(string(req.Params), "gate/release") {
			if held == nil {
				os.Exit(6)
			}
			frame, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: held.ID, Result: []byte("{}")})
			if e != nil {
				os.Exit(4)
			}
			if _, e = os.Stdout.Write(append(frame, '\n')); e != nil {
				os.Exit(5)
			}
			held = nil
		}
		result := []byte("{}")
		if strings.Contains(string(req.Params), "gate/logical") {
			result = []byte("\"" + strings.Repeat("x", multiplexedResponseLimit-128) + "\"")
		}
		if strings.Contains(string(req.Params), "gate/overflow") {
			if n != 2 {
				os.Exit(3)
			}
			result = []byte("\"" + strings.Repeat("x", multiplexedResponseLimit) + "\"")
		}
		frame, e := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: req.ID, Result: result})
		if e != nil {
			os.Exit(4)
		}
		if _, e = os.Stdout.Write(append(frame, '\n')); e != nil {
			os.Exit(5)
		}
	}
	os.Exit(0)
}

func TestMultiplexedRealFxMultiPendingOverflow(t *testing.T)      { runRealFxGate(t, false) }
func TestMultiplexedRealFxLogicalGenerationRecovery(t *testing.T) { runRealFxGate(t, true) }
func runRealFxGate(t *testing.T, logicalOnly bool) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	var child *stdioCommandTransport
	var factory *multiplexedStdioFactory
	app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
		child = newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lc, shutdown)
		raw, e := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestRealFxGateChild$", "--", "gate-child"}})
		if e != nil {
			return e
		}
		f, e := NewMultiplexedStdioForwardingTransport(raw, 2, false)
		if e != nil {
			return e
		}
		factory = f.(*multiplexedStdioFactory)
		return nil
	}))
	require.NoError(t, app.Err())
	require.NoError(t, app.Start(ctx))
	defer app.Stop(ctx)
	factory.manager.mu.Lock()
	next, newGen := factory.manager.router, factory.manager.generation
	factory.manager.mu.Unlock()
	id, e := jsonrpc.MakeID("first")
	require.NoError(t, e)
	if !logicalOnly {
		a, e := factory.Connect(ctx)
		require.NoError(t, e)
		defer a.Close()
		b, e := factory.Connect(ctx)
		require.NoError(t, e)
		defer b.Close()
		r := a.(*multiplexedForwardingConnection).router
		gen := child.Generation()

		wr, e := a.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/call", Params: []byte(`{"name":"gate/hold","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`)})
		require.NoError(t, e)
		require.Nil(t, wr.PreservedError)
		r.mu.Lock()
		n := len(r.pending)
		r.mu.Unlock()
		require.Equal(t, 1, n)
		id2, e := jsonrpc.MakeID("second")
		require.NoError(t, e)
		wr, e = b.Write(ctx, nil, &jsonrpc.Request{ID: id2, Method: "tools/call", Params: []byte(`{"name":"gate/overflow","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`)})
		require.NoError(t, e)
		require.Nil(t, wr.PreservedError)
		for _, c := range []ForwardingConnection{a, b} {
			msg, e := c.Read(ctx)
			require.Error(t, e)
			require.Nil(t, msg)
			require.NoError(t, c.Close())
		}
		select {
		case <-r.done:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
		r.mu.Lock()
		n = len(r.pending)
		terminal := r.terminal
		r.mu.Unlock()
		require.Zero(t, n)
		require.ErrorContains(t, terminal, "frame exceeds")
		require.Eventually(t, func() bool {
			factory.manager.mu.Lock()
			defer factory.manager.mu.Unlock()
			return factory.manager.generation > gen && factory.manager.router != nil
		}, 10*time.Second, 20*time.Millisecond)
		c, e := factory.Connect(ctx)
		require.NoError(t, e)
		defer c.Close()
		next = c.(*multiplexedForwardingConnection).router
		require.NotSame(t, r, next)
		newGen = child.Generation()
		require.Greater(t, newGen, gen)
		wr, e = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/call", Params: []byte(`{"name":"gate/hold","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`)})
		require.NoError(t, e)
		require.Nil(t, wr.PreservedError)
		next.mu.Lock()
		n = len(next.pending)
		next.mu.Unlock()
		require.Equal(t, 1, n)
		factory.manager.childLost(gen)
		child.childLost(gen, "stale fixture", nil, "stale fixture")
		require.Equal(t, newGen, child.Generation())
		factory.manager.mu.Lock()
		current, g := factory.manager.router, factory.manager.generation
		factory.manager.mu.Unlock()
		require.Same(t, next, current)
		require.Equal(t, newGen, g)
		next.mu.Lock()
		n = len(next.pending)
		next.mu.Unlock()
		require.Equal(t, 1, n)
		release, e := factory.Connect(ctx)
		require.NoError(t, e)
		defer release.Close()
		wr, e = release.Write(ctx, nil, &jsonrpc.Request{ID: id2, Method: "tools/call", Params: []byte(`{"name":"gate/release","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`)})
		require.NoError(t, e)
		require.Nil(t, wr.PreservedError)
		reply, e := release.Read(ctx)
		require.NoError(t, e)
		require.Equal(t, id2, reply.(*jsonrpc.Response).ID)
		require.NoError(t, release.Close())
		msg, e := c.Read(ctx)
		require.NoError(t, e)
		require.Equal(t, id, msg.(*jsonrpc.Response).ID)
		require.NoError(t, c.Close())
		return
	}
	longID, e := jsonrpc.MakeID(strings.Repeat("b", 4096))
	require.NoError(t, e)
	for _, name := range []string{"gate/logical", "ping"} {
		conn, e := factory.Connect(ctx)
		require.NoError(t, e)
		require.Same(t, next, conn.(*multiplexedForwardingConnection).router)
		requestID := id
		if name == "gate/logical" {
			requestID = longID
		}
		params := strings.Replace(`{"name":"PLACE","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`, "PLACE", name, 1)
		wr, e := conn.Write(ctx, nil, &jsonrpc.Request{ID: requestID, Method: "tools/call", Params: []byte(params)})
		require.NoError(t, e)
		require.Nil(t, wr.PreservedError)
		msg, e := conn.Read(ctx)
		require.NoError(t, e)
		response := msg.(*jsonrpc.Response)
		require.Equal(t, requestID, response.ID)
		if name == "gate/logical" {
			require.ErrorContains(t, response.Error, "mailbox size limit")
		} else {
			require.NoError(t, response.Error)
			require.JSONEq(t, "{}", string(response.Result))
		}
		require.NoError(t, conn.Close())
		require.Equal(t, newGen, child.Generation())
		factory.manager.mu.Lock()
		current, g := factory.manager.router, factory.manager.generation
		factory.manager.mu.Unlock()
		require.Same(t, next, current)
		require.Equal(t, newGen, g)
	}
}
