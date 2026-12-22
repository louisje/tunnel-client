//go:build !windows

package e2e_test

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

func runRuntimeBuild(cmd *exec.Cmd) ([]byte, error) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error {
		err := syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		if errors.Is(err, syscall.ESRCH) {
			return os.ErrProcessDone
		}
		return err
	}
	cmd.WaitDelay = time.Second
	return cmd.CombinedOutput()
}

func TestRuntimeBuildGroupCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	ready := filepath.Join(t.TempDir(), "ready")
	cmd := exec.CommandContext(ctx, "sh", "-c", `sleep 300 & echo $! > "$1"; wait`, "fixture", ready)
	done := make(chan error, 1)
	go func() { _, err := runRuntimeBuild(cmd); done <- err }()
	require.Eventually(t, func() bool { b, e := os.ReadFile(ready); return e == nil && strings.HasSuffix(string(b), "\n") }, time.Second, time.Millisecond)
	b, e := os.ReadFile(ready)
	require.NoError(t, e)
	pid, e := strconv.Atoi(strings.TrimSpace(string(b)))
	require.NoError(t, e)
	require.NoError(t, syscall.Kill(pid, 0))
	cancel()
	select {
	case e := <-done:
		require.Error(t, e)
	case <-time.After(5 * time.Second):
		t.Fatal("build wait did not complete")
	}
	require.NotNil(t, cmd.ProcessState)
	require.Eventually(t, func() bool {
		if errors.Is(syscall.Kill(pid, 0), syscall.ESRCH) {
			return true
		}
		// A killed orphan may remain a zombie until its system reaper runs.
		if runtime.GOOS != "linux" {
			state, err := exec.Command("ps", "-o", "stat=", "-p", strconv.Itoa(pid)).Output()
			return err == nil && strings.HasPrefix(strings.TrimSpace(string(state)), "Z")
		}
		b, e := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
		if e != nil {
			return false
		}
		i := strings.LastIndex(string(b), ") ")
		return i >= 0 && strings.HasPrefix(string(b)[i+2:], "Z ")
	}, time.Second, time.Millisecond)
}
