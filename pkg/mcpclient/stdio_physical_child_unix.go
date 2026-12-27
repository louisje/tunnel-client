//go:build !windows

package mcpclient

import (
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"syscall"
)

type execPhysicalChild struct {
	cmd    *exec.Cmd
	stdin  io.WriteCloser
	stdout io.ReadCloser

	cClose physicalCloseTracker
	cInput physicalCloseTracker
}

func newStdioPhysicalChild(cmd *exec.Cmd) (stdioPhysicalChild, io.WriteCloser, io.ReadCloser, error) {
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, nil, nil, err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		_ = stdin.Close()
		return nil, nil, nil, err
	}
	cmd.Stderr = os.Stderr
	child := &execPhysicalChild{cmd: cmd, stdin: stdin, stdout: stdout}
	return child, stdin, stdout, nil
}

func (p *execPhysicalChild) Start() error { return p.cmd.Start() }
func (p *execPhysicalChild) PID() int {
	if p.cmd.Process == nil {
		return 0
	}
	return p.cmd.Process.Pid
}
func (p *execPhysicalChild) Wait() error { return p.cmd.Wait() }
func (p *execPhysicalChild) Signal(signal os.Signal) error {
	if p.cmd.Process == nil {
		return os.ErrProcessDone
	}
	sig, ok := signal.(syscall.Signal)
	if !ok {
		return p.cmd.Process.Signal(os.Interrupt)
	}
	return p.cmd.Process.Signal(sig)
}
func (p *execPhysicalChild) Kill() error {
	if p.cmd.Process == nil {
		return os.ErrProcessDone
	}
	return p.cmd.Process.Kill()
}
func (p *execPhysicalChild) Close() error {
	return p.CloseWithContext(context.Background())
}
func (p *execPhysicalChild) CloseWithContext(ctx context.Context) error {
	return p.cClose.close(ctx, p.closeOwned)
}
func (p *execPhysicalChild) closeOwned() error {
	var errs []error
	if p.stdin != nil {
		if err := p.stdin.Close(); err != nil && !errors.Is(err, os.ErrClosed) {
			errs = append(errs, err)
		}
	}
	if p.stdout != nil {
		if err := p.stdout.Close(); err != nil && !errors.Is(err, os.ErrClosed) {
			errs = append(errs, err)
		}
	}
	return errors.Join(errs...)
}
func (p *execPhysicalChild) CloseInputWithContext(ctx context.Context) error {
	return p.cInput.close(ctx, func() error {
		if p.stdin == nil {
			return nil
		}
		if err := p.stdin.Close(); errors.Is(err, os.ErrClosed) {
			return nil
		} else {
			return err
		}
	})
}
