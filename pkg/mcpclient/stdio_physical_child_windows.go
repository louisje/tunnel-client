//go:build windows

package mcpclient

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
)

type windowsPhysicalChild struct {
	cmd    *exec.Cmd
	owner  *windowsJobProcess
	stdin  *deferredChildPipe
	stdout *deferredChildPipe

	cClose physicalCloseTracker
	cInput physicalCloseTracker
}

func newStdioPhysicalChild(cmd *exec.Cmd) (stdioPhysicalChild, io.WriteCloser, io.ReadCloser, error) {
	stdin, stdout := &deferredChildPipe{}, &deferredChildPipe{}
	child := &windowsPhysicalChild{cmd: cmd, stdin: stdin, stdout: stdout}
	return child, stdin, stdout, nil
}

func (p *windowsPhysicalChild) Start() error {
	owner, err := startWindowsJobProcess(p.cmd)
	p.owner = owner
	if owner != nil {
		p.stdin.bindWriter(owner.Stdin)
		p.stdout.bindReader(owner.Stdout)
	}
	return err
}

func (p *windowsPhysicalChild) PID() int {
	if p.owner == nil {
		return 0
	}
	return p.owner.PID()
}
func (p *windowsPhysicalChild) Wait() error {
	if p.owner == nil {
		return fmt.Errorf("Windows Job owner was not created")
	}
	return p.owner.Wait()
}
func (p *windowsPhysicalChild) Signal(sig os.Signal) error {
	if p.owner == nil {
		return os.ErrProcessDone
	}
	return p.owner.Signal(sig)
}
func (p *windowsPhysicalChild) Kill() error {
	if p.owner == nil {
		return os.ErrProcessDone
	}
	return p.owner.Kill()
}
func (p *windowsPhysicalChild) Close() error {
	return p.CloseWithContext(context.Background())
}

func (p *windowsPhysicalChild) CloseWithContext(ctx context.Context) error {
	return p.cClose.close(ctx, p.closeOwned)
}

func (p *windowsPhysicalChild) closeOwned() error {
	if p.owner != nil {
		if err := p.owner.Close(); err != nil {
			return err
		}
	}
	var errs []error
	if err := p.stdin.Close(); err != nil {
		errs = append(errs, err)
	}
	if err := p.stdout.Close(); err != nil {
		errs = append(errs, err)
	}
	return errors.Join(errs...)
}

func (p *windowsPhysicalChild) CloseInputWithContext(ctx context.Context) error {
	return p.cInput.close(ctx, p.stdin.Close)
}
