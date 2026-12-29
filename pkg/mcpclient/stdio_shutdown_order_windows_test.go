//go:build windows

package mcpclient

import (
	"context"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/openai/tunnel-client/pkg/config"
	"github.com/stretchr/testify/require"
	"go.uber.org/fx"
)

type trackedBlockingStdoutReader struct {
	reader io.ReadCloser
}

//go:noinline
func (r *trackedBlockingStdoutReader) Read(p []byte) (int, error) {
	return r.reader.Read(p)
}

func (r *trackedBlockingStdoutReader) Close() error {
	return r.reader.Close()
}

func awaitTrackedWindowsPipeRead(t *testing.T) {
	t.Helper()
	deadline := time.NewTimer(2 * time.Second)
	defer deadline.Stop()
	ticker := time.NewTicker(time.Millisecond)
	defer ticker.Stop()
	for {
		buf := make([]byte, 1<<20)
		n := runtime.Stack(buf, true)
		for _, stack := range strings.Split(string(buf[:n]), "\ngoroutine ") {
			if strings.Contains(stack, "trackedBlockingStdoutReader).Read") && strings.Contains(stack, "syscall.ReadFile") {
				return
			}
		}
		select {
		case <-deadline.C:
			t.Fatal("owned stdio reader did not reach a pending Windows pipe read")
		case <-ticker.C:
		}
	}
}

func TestMultiplexedFxShutdownStopsChildBeforeClosingBlockedStdout(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	var child *stdioCommandTransport
	var f *multiplexedStdioFactory
	app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
		child = newStdioCommandTransport(nil, lc, shutdown)
		transport, err := child.Transport(&config.MCPConfig{
			CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"},
		})
		if err != nil {
			return err
		}
		forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
		if err != nil {
			return err
		}
		f = forwarder.(*multiplexedStdioFactory)
		return nil
	}))
	require.NoError(t, app.Err())
	defer func() {
		stopCtx, stopCancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer stopCancel()
		_ = app.Stop(stopCtx)
	}()

	rawReader, ok := child.transport.Reader.(*stdioEOFReader)
	require.True(t, ok)
	fileReader, ok := rawReader.reader.(io.ReadCloser)
	require.True(t, ok)
	rawReader.reader = &trackedBlockingStdoutReader{reader: fileReader}
	require.NoError(t, app.Start(ctx))

	conn, err := f.Connect(ctx)
	require.NoError(t, err)
	defer conn.Close()

	id, err := jsonrpc.MakeID("shutdown-blocked-reader")
	require.NoError(t, err)
	_, err = conn.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
	require.NoError(t, err)
	_, err = conn.Read(ctx)
	require.NoError(t, err)

	awaitTrackedWindowsPipeRead(t)
	child.mu.Lock()
	waitDone := child.waitDone
	child.mu.Unlock()
	select {
	case <-waitDone:
		t.Fatal("owned child exited before reverse-order mux shutdown")
	default:
	}

	f.manager.mu.Lock()
	router := f.manager.router
	f.manager.mu.Unlock()
	require.NotNil(t, router)

	require.NoError(t, app.Stop(ctx))
	select {
	case <-waitDone:
	default:
		t.Fatal("Fx shutdown returned before owned child exit was observed")
	}
	select {
	case <-router.done:
	default:
		t.Fatal("Fx shutdown returned before its reader goroutine exited")
	}
	require.Zero(t, child.StdioRuntimeInfo().PID)
}

func TestWindowsPipeFailureChild(t *testing.T) {
	if len(os.Args) != 4 || os.Args[2] != "--" {
		return
	}
	_ = os.Stdin.Close()
	if err := os.WriteFile(os.Args[3], []byte("ready"), 0o600); err != nil {
		os.Exit(3)
	}
	for {
		time.Sleep(time.Second)
	}
}

func awaitOwnedMarker(t *testing.T, path string) {
	t.Helper()
	deadline := time.NewTimer(2 * time.Second)
	defer deadline.Stop()
	ticker := time.NewTicker(time.Millisecond)
	defer ticker.Stop()
	for {
		if _, err := os.Stat(path); err == nil {
			return
		}
		select {
		case <-deadline.C:
			t.Fatal("owned child did not publish its ready marker")
		case <-ticker.C:
		}
	}
}

func newWindowsPipeFailureApp(t *testing.T, marker string) (*fx.App, *stdioCommandTransport, *multiplexedStdioFactory) {
	t.Helper()
	var child *stdioCommandTransport
	var factory *multiplexedStdioFactory
	app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
		child = newStdioCommandTransport(nil, lc, shutdown)
		transport, err := child.Transport(&config.MCPConfig{
			CommandArgs: []string{os.Args[0], "-test.run=^TestWindowsPipeFailureChild$", "--", marker},
		})
		if err != nil {
			return err
		}
		forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
		if err != nil {
			return err
		}
		factory = forwarder.(*multiplexedStdioFactory)
		return nil
	}))
	require.NoError(t, app.Err())
	return app, child, factory
}

func trackWindowsChildStdout(t *testing.T, child *stdioCommandTransport) {
	t.Helper()
	rawReader, ok := child.transport.Reader.(*stdioEOFReader)
	require.True(t, ok)
	fileReader, ok := rawReader.reader.(io.ReadCloser)
	require.True(t, ok)
	rawReader.reader = &trackedBlockingStdoutReader{reader: fileReader}
}

func awaitClosed(t *testing.T, name string, done <-chan struct{}) {
	t.Helper()
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		t.Fatalf("timed out waiting for %s cleanup", name)
	}
}

func TestMultiplexedChildLossStopsChildBeforeRetiringBlockedRouter(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	marker := filepath.Join(t.TempDir(), "child-ready")
	app, child, factory := newWindowsPipeFailureApp(t, marker)
	defer func() {
		stopCtx, stopCancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer stopCancel()
		_ = app.Stop(stopCtx)
	}()
	trackWindowsChildStdout(t, child)
	require.NoError(t, app.Start(ctx))
	awaitOwnedMarker(t, marker)
	awaitTrackedWindowsPipeRead(t)

	child.mu.Lock()
	initialGeneration := child.generation
	initialWaitDone := child.waitDone
	child.mu.Unlock()
	select {
	case <-initialWaitDone:
		t.Fatal("synthetic child exited before inducing the stdin failure")
	default:
	}

	factory.manager.mu.Lock()
	router := factory.manager.router
	factory.manager.mu.Unlock()
	require.NotNil(t, router)
	conn, err := factory.Connect(ctx)
	require.NoError(t, err)
	defer conn.Close()
	id, err := jsonrpc.MakeID("child-lost-with-reader-blocked")
	require.NoError(t, err)
	writeDone := make(chan error, 1)
	go func() {
		_, writeErr := conn.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
		writeDone <- writeErr
	}()
	select {
	case writeErr := <-writeDone:
		require.Error(t, writeErr)
	case <-time.After(2 * time.Second):
		t.Fatal("child-loss write callback blocked on the owned stdout reader")
	}

	child.mu.Lock()
	recoveryDone := child.recoveryDone
	child.mu.Unlock()
	require.NotNil(t, recoveryDone)
	// Stop immediately while the recovery worker owns termination. This must
	// cancel recovery without allowing a replacement child to start.
	require.NoError(t, app.Stop(ctx))
	awaitClosed(t, "child wait", initialWaitDone)
	awaitClosed(t, "recovery owner", recoveryDone)
	awaitClosed(t, "mux reader", router.done)
	require.Equal(t, initialGeneration+1, child.Generation())
	require.Zero(t, child.StdioRuntimeInfo().PID)
}

func TestMultiplexedFxStopDeadlineRetainsCleanupOwner(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "child-ready")
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(nil, lifecycle, &stubShutdowner{})
	transport, err := child.Transport(&config.MCPConfig{
		CommandArgs: []string{os.Args[0], "-test.run=^TestWindowsPipeFailureChild$", "--", marker},
	})
	require.NoError(t, err)
	forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
	require.NoError(t, err)
	factory := forwarder.(*multiplexedStdioFactory)
	trackWindowsChildStdout(t, child)
	startCtx, startCancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer startCancel()
	require.NoError(t, lifecycle.hooks[0].OnStart(startCtx))
	require.NoError(t, lifecycle.hooks[1].OnStart(startCtx))
	awaitOwnedMarker(t, marker)
	awaitTrackedWindowsPipeRead(t)
	child.mu.Lock()
	waitDone := child.waitDone
	child.mu.Unlock()

	// Hold recovery ownership until the stop deadline has been observed.
	recoveryBarrier := make(chan struct{})
	child.mu.Lock()
	child.recoveryDone = recoveryBarrier
	child.mu.Unlock()
	var releaseOnce sync.Once
	release := func() {
		releaseOnce.Do(func() {
			child.mu.Lock()
			child.recoveryDone = nil
			child.mu.Unlock()
			close(recoveryBarrier)
		})
	}
	defer release()
	stopCtx, stopCancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	err = lifecycle.hooks[1].OnStop(stopCtx)
	stopCancel()
	require.Error(t, err)
	factory.mu.Lock()
	cleanupDone := factory.cleanupDone
	factory.mu.Unlock()
	require.NotNil(t, cleanupDone, "deadline path must retain a tracked cleanup owner")

	release()
	childStopCtx, childStopCancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer childStopCancel()
	_ = lifecycle.hooks[0].OnStop(childStopCtx)
	awaitClosed(t, "tracked Fx cleanup", cleanupDone)
	awaitClosed(t, "child wait after deadline", waitDone)
	factory.manager.mu.Lock()
	var router *multiplexedRouter
	if factory.manager.router != nil {
		router = factory.manager.router
	}
	factory.manager.mu.Unlock()
	if router != nil {
		awaitClosed(t, "mux reader after deadline", router.done)
	}
	require.Zero(t, child.StdioRuntimeInfo().PID)
}

func TestStdioRestartStopOwnsChildUntilStartCallbackReturns(t *testing.T) {
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(nil, lifecycle, &stubShutdowner{})
	command := helperCommandArgs("exit_once:" + filepath.Join(t.TempDir(), "first-run"))
	_, err := child.Transport(&config.MCPConfig{CommandArgs: command})
	require.NoError(t, err)

	callbackEntered := make(chan struct{})
	callbackRelease := make(chan struct{})
	released := false
	defer func() {
		if !released {
			close(callbackRelease)
		}
	}()
	child.onChildStarted = func(generation uint64, _ int) {
		if generation > 1 {
			close(callbackEntered)
			<-callbackRelease
		}
	}
	stop := startStdioCommand(t, lifecycle.hooks[0])
	select {
	case <-callbackEntered:
	case <-time.After(5 * time.Second):
		t.Fatal("replacement child did not reach its start callback")
	}

	child.mu.Lock()
	waitDone := child.waitDone
	child.mu.Unlock()
	stopDone := make(chan error, 1)
	go func() { stopDone <- stop() }()
	deadline := time.NewTimer(time.Second)
	ticker := time.NewTicker(time.Millisecond)
	defer deadline.Stop()
	defer ticker.Stop()
	for {
		child.mu.Lock()
		stopping := child.stopping
		child.mu.Unlock()
		if stopping {
			break
		}
		select {
		case <-deadline.C:
			t.Fatal("stop did not claim the recovery-owned child")
		case <-ticker.C:
		}
	}
	select {
	case err := <-stopDone:
		t.Fatalf("stop returned before the recovery callback was released: %v", err)
	default:
	}
	close(callbackRelease)
	released = true
	select {
	case err := <-stopDone:
		require.NoError(t, err)
	case <-time.After(5 * time.Second):
		t.Fatal("stop did not join the just-started child")
	}
	awaitClosed(t, "replacement child wait", waitDone)
	require.Zero(t, child.StdioRuntimeInfo().PID)
}
