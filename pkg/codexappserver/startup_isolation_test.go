package codexappserver

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"sync"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

// Verifies snapshot availability while OS startup is gated.
func TestBridgeStartupSnapshotNonblocking(t *testing.T) {
	b := NewBridge(nil, nil)
	entered, release := make(chan struct{}), make(chan struct{})
	injected := errors.New("injected start failure")
	b.startCommand = func(*exec.Cmd) error { close(entered); <-release; return injected }
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	done := make(chan error, 1)
	go func() { done <- b.startProcessLocked() }()
	var once sync.Once
	unblock := func() { once.Do(func() { close(release) }) }
	defer unblock()
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("start gate not entered")
	}
	if !b.mu.TryRLock() {
		t.Fatal("startup holds state lock")
	}
	b.mu.RUnlock()
	snapshot := make(chan Snapshot, 1)
	go func() { snapshot <- b.Snapshot() }()
	select {
	case <-snapshot:
	case <-ctx.Done():
		t.Fatal("snapshot blocked during startup")
	}
	unblock()
	select {
	case err := <-done:
		require.ErrorIs(t, err, injected)
	case <-ctx.Done():
		t.Fatal("startup did not exit")
	}
}

func TestBridgeStopDuringGatedStart(t *testing.T) {
	b := NewBridge(nil, nil)
	entered, release := make(chan struct{}), make(chan struct{})
	var once sync.Once
	unblock := func() { once.Do(func() { close(release) }) }
	defer unblock()
	b.startCommand = func(*exec.Cmd) error { close(entered); <-release; return errors.New("injected start failure") }
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	started := make(chan error, 1)
	go func() { started <- b.EnsureStarted(ctx) }()
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("start not entered")
	}
	require.True(t, b.Snapshot().Starting)
	stopCtx, stopCancel := context.WithCancel(ctx)
	stopCancel()
	require.ErrorIs(t, b.Stop(stopCtx), context.Canceled)
	stopped := make(chan error, 1)
	go func() { stopped <- b.Stop(ctx) }()
	unblock()
	select {
	case err := <-stopped:
		require.NoError(t, err)
	case <-ctx.Done():
		t.Fatal("stop did not complete")
	}
	select {
	case err := <-started:
		require.Error(t, err)
	case <-ctx.Done():
		t.Fatal("start did not complete")
	}
	require.False(t, b.Snapshot().Running)
	require.False(t, b.Snapshot().Starting)
	require.Error(t, b.EnsureStarted(ctx))
}

// A real child that cannot exit cooperatively before the parent reaps it.
func TestBridgeDelayedStartChild(t *testing.T) {
	if os.Getenv("CODEX_STARTUP_ISOLATION_CHILD") != "1" {
		return
	}
	for {
		time.Sleep(time.Second)
	}
}

func TestBridgeStopReapsLateChild(t *testing.T) {
	b := NewBridge(nil, nil)
	entered, release := make(chan struct{}), make(chan struct{})
	var once sync.Once
	unblock := func() { once.Do(func() { close(release) }) }
	defer unblock()
	executable, err := os.Executable()
	require.NoError(t, err)
	// Resolve the helper before exec.Command; replacing Path later leaves Cmd.Err
	// set when the default codex or zsh executable is absent.
	b.cfg = commandConfig{command: executable, args: []string{"-test.run=^TestBridgeDelayedStartChild$"}, cwd: t.TempDir()}
	child := make(chan *exec.Cmd, 1)
	b.startCommand = func(cmd *exec.Cmd) error {
		close(entered)
		<-release
		cmd.Env = append(cmd.Env, "CODEX_STARTUP_ISOLATION_CHILD=1")
		err := cmd.Start()
		if err == nil {
			child <- cmd
		}
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	started := make(chan error, 1)
	go func() { started <- b.EnsureStarted(ctx) }()
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("start gate not entered")
	}
	stopCtx, stopCancel := context.WithCancel(ctx)
	stopCancel()
	require.ErrorIs(t, b.Stop(stopCtx), context.Canceled)
	stops := make(chan error, 8)
	for i := 0; i < 8; i++ {
		go func() { stops <- b.Stop(ctx) }()
	}
	unblock()
	var cmd *exec.Cmd
	select {
	case cmd = <-child:
	case <-ctx.Done():
		t.Fatal("child did not start")
	}
	for i := 0; i < 8; i++ {
		select {
		case err := <-stops:
			require.NoError(t, err)
		case <-ctx.Done():
			t.Fatal("stop did not finish")
		}
	}
	select {
	case err := <-started:
		require.Error(t, err)
	case <-ctx.Done():
		t.Fatal("startup did not finish")
	}
	require.NotNil(t, cmd.ProcessState)
	require.True(t, cmd.ProcessState.Exited() || !cmd.ProcessState.Success())
	// ProcessState is assigned by Wait. Do not signal an already-reaped PID:
	// the error for that operation differs on Windows.
	require.Equal(t, cmd.Process.Pid, cmd.ProcessState.Pid())
	snap := b.Snapshot()
	require.False(t, snap.Running)
	require.False(t, snap.Starting)
	require.False(t, snap.Ready)
}

func TestBridgePortableInitializationChild(t *testing.T) {
	mode := os.Getenv("CODEX_ISOLATION_INIT_MODE")
	if mode == "" {
		return
	}
	scanner := bufio.NewScanner(os.Stdin)
	encoder := json.NewEncoder(os.Stdout)
	for scanner.Scan() {
		var req struct {
			ID     json.RawMessage
			Method string
		}
		if json.Unmarshal(scanner.Bytes(), &req) != nil || len(req.ID) == 0 {
			continue
		}
		response := map[string]any{"id": req.ID, "result": map[string]any{}}
		if req.Method == "account/read" {
			if mode == "block" {
				_ = encoder.Encode(map[string]any{"method": "test/initialization-blocked"})
				continue
			}
			delete(response, "result")
			response["error"] = map[string]any{"code": -32000, "message": "injected initialization failure"}
		}
		if encoder.Encode(response) != nil {
			os.Exit(2)
		}
	}
	os.Exit(0)
}
func TestBridgePortableInitializationCleanup(t *testing.T) {
	for _, mode := range []string{"block", "fail"} {
		t.Run(mode, func(t *testing.T) {
			b := NewBridge(nil, nil)
			executable, err := os.Executable()
			require.NoError(t, err)
			b.cfg = commandConfig{command: executable, args: []string{"-test.run=^TestBridgePortableInitializationChild$"}, cwd: t.TempDir()}
			child := make(chan *exec.Cmd, 1)
			b.startCommand = func(cmd *exec.Cmd) error {
				cmd.Env = append(cmd.Env, "CODEX_ISOLATION_INIT_MODE="+mode)
				err := cmd.Start()
				if err == nil {
					child <- cmd
				}
				return err
			}
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			t.Cleanup(func() {
				c, stop := context.WithTimeout(context.Background(), 2*time.Second)
				defer stop()
				_ = b.Stop(c)
			})
			events := b.Subscribe(ctx)
			started := make(chan error, 1)
			go func() { started <- b.EnsureStarted(ctx) }()
			var cmd *exec.Cmd
			select {
			case cmd = <-child:
			case <-ctx.Done():
				t.Fatal("child did not start")
			}
			for {
				select {
				case <-ctx.Done():
					t.Fatal("initialization event missing")
				case event := <-events:
					if mode == "block" && event.Method == "test/initialization-blocked" || mode == "fail" && event.Method == "process/error" {
						goto observed
					}
				}
			}
		observed:
			stopCtx, stopCancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer stopCancel()
			require.NoError(t, b.Stop(stopCtx))
			select {
			case err := <-started:
				require.Error(t, err)
			case <-ctx.Done():
				t.Fatal("startup did not finish")
			}
			require.NotNil(t, cmd.ProcessState)
			require.True(t, cmd.ProcessState.Exited() || !cmd.ProcessState.Success())
			require.Equal(t, cmd.Process.Pid, cmd.ProcessState.Pid())
			snap := b.Snapshot()
			require.False(t, snap.Starting)
			require.False(t, snap.Running)
			require.False(t, snap.Ready)
			require.Zero(t, snap.PID)
		})
	}
}
