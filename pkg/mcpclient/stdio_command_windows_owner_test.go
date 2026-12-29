//go:build windows

package mcpclient

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/stretchr/testify/require"
	"golang.org/x/sys/windows"
	"io"
	"log/slog"
)

func TestStdioWindowsJobOwnerReapsDescendantAndRestartsAfterParentExit(t *testing.T) {
	root := strings.TrimSpace(os.Getenv("MSYS2_ROOT"))
	if runtime.GOOS != "windows" || root == "" || !filepath.IsAbs(root) {
		t.Skip("requires explicit Windows MSYS2_ROOT for the native bash fixture")
	}
	if _, err := os.Stat(filepath.Join(root, "usr", "bin", "bash.exe")); err != nil {
		t.Fatalf("MSYS2 bash unavailable: %v", err)
	}
	t.Setenv("MSYSTEM", "UCRT64")
	base, err := os.MkdirTemp(filepath.Join(root, "tmp"), "stdio job owner with spaces ")
	require.NoError(t, err)
	t.Cleanup(func() { _ = os.RemoveAll(base) })
	state := filepath.Join(base, "state with spaces")
	script := filepath.Join(base, "fixture with spaces")
	body := strings.Join([]string{
		"#!/usr/bin/env bash",
		"state=\"$1\"",
		"if [[ ! -e \"${state}.first\" ]]; then",
		"  sleep 60 &",
		"  child=$!",
		"  while [[ ! -r /proc/$child/winpid ]]; do :; done",
		"  cat /proc/$child/winpid > \"${state}.descendant\"",
		"  while [[ ! -e \"${state}.release\" ]]; do sleep 0.01; done",
		"  printf 'first-parent-ready\\n'",
		"  printf 'first-parent-stderr\\n' >&2",
		"  printf 'first\\n' > \"${state}.first\"",
		"  exit 0",
		"fi",
		"printf 'second-ready\\n'",
		"while IFS= read -r line; do :; done",
		"",
	}, "\n")
	require.NoError(t, os.WriteFile(script, []byte(body), 0600))

	lifecycle := &stubLifecycle{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	_, err = transport.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{script, state}})
	require.NoError(t, err)
	started := make(chan startedStdioChild, 2)
	transport.onChildStarted = func(generation uint64, pid int) { started <- startedStdioChild{generation: generation, pid: pid} }
	lost := make(chan uint64, 1)
	transport.SetOnChildLost(func() { lost <- transport.Generation() })
	stop := startStdioCommand(t, lifecycle.hooks[0])
	t.Cleanup(func() { _ = stop() })

	first := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(1), first.generation)
	firstOwner, ok := transport.childProcess.(*windowsPhysicalChild)
	require.True(t, ok)
	oldOwner := firstOwner.owner
	require.NotNil(t, oldOwner)

	require.Eventually(t, func() bool {
		b, e := os.ReadFile(state + ".descendant")
		return e == nil && strings.TrimSpace(string(b)) != ""
	}, 5*time.Second, 10*time.Millisecond)
	pidBytes, err := os.ReadFile(state + ".descendant")
	require.NoError(t, err)
	descendantPID, err := strconv.ParseUint(strings.TrimSpace(string(pidBytes)), 10, 32)
	require.NoError(t, err)
	h, err := windows.OpenProcess(windows.SYNCHRONIZE, false, uint32(descendantPID))
	require.NoError(t, err)
	defer windows.CloseHandle(h)
	require.NoError(t, os.WriteFile(state+".release", nil, 0600))
	select {
	case generation := <-lost:
		require.Equal(t, uint64(2), generation)
	case <-time.After(10 * time.Second):
		t.Fatal("first Bash parent did not exit and enter recovery")
	}

	second := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(3), second.generation)
	require.NotEqual(t, first.pid, second.pid)
	require.Equal(t, second.pid, transport.StdioRuntimeInfo().PID)
	require.NoError(t, oldOwner.Close())
	status, err := windows.WaitForSingleObject(h, 3000)
	require.NoError(t, err)
	require.Equal(t, uint32(windows.WAIT_OBJECT_0), status)
	require.NoError(t, stop())
}

func waitWindowsPIDExited(pid uint32, timeout time.Duration) error {
	h, err := windows.OpenProcess(windows.SYNCHRONIZE, false, pid)
	if err != nil {
		if errors.Is(err, windows.ERROR_INVALID_PARAMETER) {
			return nil
		}
		return fmt.Errorf("open owned fixture descendant process: %w", err)
	}
	defer windows.CloseHandle(h)
	deadline := time.Now().Add(timeout)
	for {
		state, err := windows.WaitForSingleObject(h, 0)
		if err != nil {
			return err
		}
		if state == uint32(windows.WAIT_OBJECT_0) {
			return nil
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("owned fixture descendant pid %d remained alive", pid)
		}
		time.Sleep(10 * time.Millisecond)
	}
}
