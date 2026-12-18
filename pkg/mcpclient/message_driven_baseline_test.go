package mcpclient

import (
	"bufio"
	"context"
	"fmt"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"io"
	"log/slog"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
)

// Use real SDK newline-delimited transport, not a stub. The server holds A
// until explicitly released; B has a separate deadline and must not reach it.
func TestMessageDrivenBaselineSerializedHeadOfLine(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	client, server := mcp.NewInMemoryTransports()
	peer, err := server.Connect(ctx)
	require.NoError(t, err)
	defer peer.Close()
	shared := newContextCancellationPreservingSharedConnectionTransport(client)
	tr := NewStdioDeadlineRetiringForwardingTransport(NewForwardingTransport(shared))
	a, err := tr.Connect(ctx)
	require.NoError(t, err)
	defer a.Close()
	aid, err := jsonrpc.MakeID("slow")
	require.NoError(t, err)
	bid, err := jsonrpc.MakeID("fast")
	require.NoError(t, err)
	writeDone := make(chan error, 1)
	go func() {
		_, err := a.Write(ctx, nil, &jsonrpc.Request{ID: aid, Method: "tools/call"})
		writeDone <- err
	}()
	msg, err := peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, aid, msg.(*jsonrpc.Request).ID)
	require.NoError(t, <-writeDone)
	started := time.Now()
	blocked, stop := context.WithTimeout(ctx, 100*time.Millisecond)
	defer stop()
	b, err := tr.Connect(blocked)
	require.ErrorIs(t, err, context.DeadlineExceeded)
	require.Nil(t, b)
	t.Logf("fast request blocked at Connect for %s while slow response withheld", time.Since(started))
	go func() { writeDone <- peer.Write(ctx, &jsonrpc.Response{ID: aid, Result: []byte("{}")}) }()
	msg, err = a.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, aid, msg.(*jsonrpc.Response).ID)
	require.NoError(t, <-writeDone)
	started = time.Now()
	b, err = tr.Connect(ctx)
	require.NoError(t, err)
	defer b.Close()
	go func() {
		_, err := b.Write(ctx, nil, &jsonrpc.Request{ID: bid, Method: "tools/call"})
		writeDone <- err
	}()
	msg, err = peer.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, bid, msg.(*jsonrpc.Request).ID)
	require.NoError(t, <-writeDone)
	go func() { writeDone <- peer.Write(ctx, &jsonrpc.Response{ID: bid, Result: []byte("{}")}) }()
	msg, err = b.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, bid, msg.(*jsonrpc.Response).ID)
	require.NoError(t, <-writeDone)
	t.Logf("fast request completed after slow release in %s", time.Since(started))
}

// The child emits an unsolicited frame before any request, then responds to
// requests. A filesystem-free handshake makes the fixture portable.
func TestMessageDrivenBaselineChild(t *testing.T) {
	if len(os.Args) != 4 || os.Args[2] != "--" || (os.Args[3] != "message-driven" && os.Args[3] != "message-driven-parallel") {
		return
	}
	fmt.Fprintln(os.Stdout, `{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test","params":{"phase":"idle"}}`)
	parallel := os.Args[3] == "message-driven-parallel"
	var wg sync.WaitGroup
	var output sync.Mutex
	scanner := bufio.NewScanner(os.Stdin)
	for scanner.Scan() {
		msg, err := jsonrpc.DecodeMessage(scanner.Bytes())
		if err != nil {
			os.Exit(2)
		}
		req, ok := msg.(*jsonrpc.Request)
		if !ok || !req.ID.IsValid() {
			continue
		}
		respond := func(req *jsonrpc.Request) {
			if req.Method == "baseline/slow" {
				output.Lock()
				fmt.Fprintln(os.Stdout, `{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test","params":{"phase":"slow"}}`)
				output.Unlock()
				time.Sleep(350 * time.Millisecond)
			}
			raw, err := jsonrpc.EncodeMessage(&jsonrpc.Response{ID: req.ID, Result: []byte("{}")})
			if err != nil {
				os.Exit(3)
			}
			output.Lock()
			fmt.Fprintln(os.Stdout, string(raw))
			output.Unlock()
		}
		if parallel {
			wg.Add(1)
			go func(req *jsonrpc.Request) { defer wg.Done(); respond(req) }(req)
		} else {
			respond(req)
		}
	}
	wg.Wait()
	os.Exit(0)
}

func TestMessageDrivenBaselinePhysicalStdio(t *testing.T) {
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	base, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}})
	require.NoError(t, err)
	startStdioCommand(t, lifecycle.hooks[0])
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	tr := NewStdioDeadlineRetiringForwardingTransport(NewForwardingTransport(newContextCancellationPreservingSharedConnectionTransport(base)))
	a, err := tr.Connect(ctx)
	require.NoError(t, err)
	// No tool request has been written. The idle frame is available only
	// because this test explicitly calls Read; the production dispatcher does not.
	msg, err := a.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, "notifications/terminal-toolkit/test", msg.(*jsonrpc.Request).Method)
	require.JSONEq(t, `{"phase":"idle"}`, string(msg.(*jsonrpc.Request).Params))
	id, err := jsonrpc.MakeID("slow")
	require.NoError(t, err)
	_, err = a.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "baseline/slow"})
	require.NoError(t, err)
	msg, err = a.Read(ctx)
	require.NoError(t, err)
	require.JSONEq(t, `{"phase":"slow"}`, string(msg.(*jsonrpc.Request).Params))
	blocked, stop := context.WithTimeout(ctx, 50*time.Millisecond)
	defer stop()
	b, err := tr.Connect(blocked)
	require.ErrorIs(t, err, context.DeadlineExceeded)
	require.Nil(t, b)
	msg, err = a.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	b, err = tr.Connect(ctx)
	require.NoError(t, err)
	fast, err := jsonrpc.MakeID("fast")
	require.NoError(t, err)
	_, err = b.Write(ctx, nil, &jsonrpc.Request{ID: fast, Method: "baseline/fast"})
	require.NoError(t, err)
	msg, err = b.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, fast, msg.(*jsonrpc.Response).ID)
	t.Log("physical child: idle notification readable with explicit Read; fast Connect blocked during slow call")
}
