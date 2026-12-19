package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"log/slog"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/openai/tunnel-client/pkg/config"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/stretchr/testify/require"
)

type lifecycleBlockedWriter struct {
	entered chan struct{}
	release chan struct{}
	once    sync.Once
	calls   atomic.Int64
}

func (w *lifecycleBlockedWriter) Write(p []byte) (int, error) {
	w.calls.Add(1)
	w.once.Do(func() { close(w.entered) })
	<-w.release
	return len(p), nil
}
func lifecycleAwait(t *testing.T, ch <-chan struct{}) {
	t.Helper()
	select {
	case <-ch:
	case <-time.After(5 * time.Second):
		t.Fatal("lifecycle event blocked")
	}
}

func TestStdioLifecycleLoggingBlockedSink(t *testing.T) {
	for _, policy := range []runtimeconfig.StdioFailurePolicy{runtimeconfig.StdioFailurePolicyRestart, runtimeconfig.StdioFailurePolicyExit} {
		t.Run(string(policy), func(t *testing.T) {
			w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
			defer close(w.release)
			lc := &stubLifecycle{}
			shutdown := &stubShutdowner{ch: make(chan struct{}, 1)}
			tr := newStdioCommandTransport(slog.New(slog.NewTextHandler(w, nil)), lc, shutdown)
			started := make(chan startedStdioChild, 4)
			tr.onChildStarted = func(g uint64, p int) { started <- startedStdioChild{g, p} }
			_, err := tr.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("exit_once:" + filepath.Join(t.TempDir(), "first")), StdioFailurePolicy: policy})
			require.NoError(t, err)
			stop := startStdioCommand(t, lc.hooks[0])
			lifecycleAwait(t, w.entered)
			first := expectStartedStdioChild(t, started)
			if policy == runtimeconfig.StdioFailurePolicyRestart {
				second := expectStartedStdioChild(t, started)
				require.Greater(t, second.generation, first.generation)
				require.NotEqual(t, first.pid, second.pid)
				tr.childLost(first.generation, "stale", nil, "stale")
				require.Equal(t, second.generation, tr.Generation())
			} else {
				lifecycleAwait(t, shutdown.ch)
			}
			require.NoError(t, stop())
			require.EqualValues(t, 1, w.calls.Load())
		})
	}
}

func TestStdioLifecycleLoggingBoundedWorker(t *testing.T) {
	w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	var release sync.Once
	defer release.Do(func() { close(w.release) })
	logger := slog.New(slog.NewTextHandler(w, nil))
	var l stdioLifecycleLogger
	l.enqueue(logger, slog.LevelInfo, "first")
	lifecycleAwait(t, w.entered)
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := 0; j < 100; j++ {
				l.enqueue(logger, slog.LevelWarn, "overflow")
			}
		}()
	}
	wg.Wait()
	require.Len(t, l.queue, stdioLifecycleLogCapacity)
	require.EqualValues(t, 800-stdioLifecycleLogCapacity, l.dropped)
	require.EqualValues(t, 1, w.calls.Load())
	done := l.done
	l.close()
	l.enqueue(logger, slog.LevelInfo, "late")
	require.Equal(t, done, l.done)
	require.Empty(t, l.queue)
	release.Do(func() { close(w.release) })
	lifecycleAwait(t, done)
	require.EqualValues(t, 1, w.calls.Load())
}

type lifecycleRecordingWriter chan string

func (w lifecycleRecordingWriter) Write(p []byte) (int, error) { w <- string(p); return len(p), nil }

func TestStdioLifecycleLoggingDelivery(t *testing.T) {
	w := make(lifecycleRecordingWriter, 4)
	var l stdioLifecycleLogger
	logger := slog.New(slog.NewTextHandler(w, nil))
	defer l.close()
	l.enqueue(logger, slog.LevelInfo, "started", "generation", 1)
	l.enqueue(logger, slog.LevelWarn, "exited", "reason", "test")
	for _, expected := range []string{"level=INFO msg=started generation=1", "level=WARN msg=exited reason=test"} {
		select {
		case got := <-w:
			require.Contains(t, got, expected)
		case <-time.After(5 * time.Second):
			t.Fatal("missing log")
		}
	}
	l.close()
	lifecycleAwait(t, l.done)
}

func TestStdioLifecycleLoggingCloseRace(t *testing.T) {
	for i := 0; i < 32; i++ {
		w := make(lifecycleRecordingWriter, 64)
		logger := slog.New(slog.NewTextHandler(w, nil))
		var l stdioLifecycleLogger
		var wg sync.WaitGroup
		for j := 0; j < 8; j++ {
			wg.Add(1)
			go func() { defer wg.Done(); l.enqueue(logger, slog.LevelInfo, "race") }()
		}
		wg.Add(1)
		go func() { defer wg.Done(); l.close() }()
		wg.Wait()
		require.True(t, l.closed)
		if l.done != nil {
			lifecycleAwait(t, l.done)
		}
	}
}

func TestStdioLifecycleLoggingRestartFailure(t *testing.T) {
	w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	defer close(w.release)
	lc := &stubLifecycle{}
	tr := newStdioCommandTransport(slog.New(slog.NewTextHandler(w, nil)), lc, &stubShutdowner{})
	_, err := tr.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("wait")})
	require.NoError(t, err)
	// Replace only the future restart command before the child starts.
	tr.commandArgs = []string{filepath.Join(t.TempDir(), "missing-executable")}
	stop := startStdioCommand(t, lc.hooks[0])
	lifecycleAwait(t, w.entered)
	proc, err := os.FindProcess(tr.StdioRuntimeInfo().PID)
	require.NoError(t, err)
	require.NoError(t, proc.Kill())
	require.Eventually(t, func() bool {
		tr.lifecycleLog.mu.Lock()
		defer tr.lifecycleLog.mu.Unlock()
		return len(tr.lifecycleLog.queue) >= 3
	}, 5*time.Second, 20*time.Millisecond)
	require.NoError(t, stop())
	require.EqualValues(t, 1, w.calls.Load())
}

func TestStdioLifecycleLoggingMultiplexer(t *testing.T) {
	w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	defer close(w.release)
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	lc := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewTextHandler(w, nil)), lc, &stubShutdowner{})
	transport, err := child.Transport(&config.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}})
	require.NoError(t, err)
	forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
	require.NoError(t, err)
	f := forwarder.(*multiplexedStdioFactory)
	stop := startStdioCommand(t, lc.hooks[0])
	require.NoError(t, lc.hooks[1].OnStart(ctx))
	defer lc.hooks[1].OnStop(context.Background())
	lifecycleAwait(t, w.entered)
	generation := child.Generation()
	proc, err := os.FindProcess(child.StdioRuntimeInfo().PID)
	require.NoError(t, err)
	require.NoError(t, proc.Kill())
	require.Eventually(t, func() bool {
		f.manager.mu.Lock()
		defer f.manager.mu.Unlock()
		return f.manager.generation > generation && f.manager.router != nil
	}, 10*time.Second, 20*time.Millisecond)
	c, err := f.Connect(ctx)
	require.NoError(t, err)
	defer c.Close()
	id, err := jsonrpc.MakeID("blocked-sink")
	require.NoError(t, err)
	_, err = c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
	require.NoError(t, err)
	_, err = c.Read(ctx)
	require.NoError(t, err)
	require.NoError(t, lc.hooks[1].OnStop(ctx))
	require.NoError(t, stop())
}

// Closing the factory without canceling its lifecycle context forces the
// actual eager child-start callback to take the installation-error branch.
func TestStdioLifecycleLoggingReaderInstallationFailure(t *testing.T) {
	w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	defer close(w.release)
	lc := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewTextHandler(w, nil)), lc, &stubShutdowner{})
	transport, err := child.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("wait")})
	require.NoError(t, err)
	forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
	require.NoError(t, err)
	f := forwarder.(*multiplexedStdioFactory)
	defer lc.hooks[1].OnStop(context.Background())
	f.Close()
	child.logInfo(context.Background(), "block sink before start")
	lifecycleAwait(t, w.entered)
	stop := startStdioCommand(t, lc.hooks[0])
	child.lifecycleLog.mu.Lock()
	entries := len(child.lifecycleLog.queue)
	var messages []string
	for i := 0; i < entries; i++ {
		entry := <-child.lifecycleLog.queue
		messages = append(messages, entry.message)
	}
	child.lifecycleLog.mu.Unlock()
	require.Contains(t, messages, "multiplexed stdio reader installation failed")
	require.NoError(t, stop())
	require.EqualValues(t, 1, w.calls.Load())
}
