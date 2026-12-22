//go:build windows

package e2e_test

import (
	"bytes"
	"os/exec"
	"sync"
	"time"
)

func runRuntimeBuild(cmd *exec.Cmd) ([]byte, error) {
	var output bytes.Buffer
	cmd.Stdout = &output
	cmd.Stderr = &output
	var mu sync.Mutex
	var closeJob func()
	cmd.Cancel = func() error {
		mu.Lock()
		defer mu.Unlock()
		if closeJob != nil {
			closeJob()
			closeJob = nil
		}
		return cmd.Process.Kill()
	}
	cmd.WaitDelay = time.Second
	mu.Lock()
	if err := cmd.Start(); err != nil {
		mu.Unlock()
		return nil, err
	}
	job, err := runtimeArtifactJob(cmd.Process.Pid)
	if err != nil {
		_ = cmd.Process.Kill()
		mu.Unlock()
		_ = cmd.Wait()
		return output.Bytes(), err
	}
	closeJob = job
	mu.Unlock()
	err = cmd.Wait()
	mu.Lock()
	if closeJob != nil {
		closeJob()
		closeJob = nil
	}
	mu.Unlock()
	return output.Bytes(), err
}
