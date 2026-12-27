package mcpclient

import (
	"context"
	"errors"
	"io"
	"os"
	"sync"
)

// stdioPhysicalChild owns one physical stdio child generation. Logical MCP
// request cancellation must never call Kill on this interface.
type stdioPhysicalChild interface {
	Start() error
	PID() int
	Wait() error
	Signal(signal os.Signal) error
	Kill() error
	Close() error
	CloseWithContext(context.Context) error
	CloseInputWithContext(context.Context) error
}

type physicalCloseAttempt struct {
	done chan struct{}
	err  error
}

// physicalCloseTracker keeps the one in-flight cleanup attempt attached to its
// generation. Callers that time out can join the same attempt later; a new
// attempt is allowed only after a completed attempt returned an error.
type physicalCloseTracker struct {
	mu      sync.Mutex
	current *physicalCloseAttempt
}

func (t *physicalCloseTracker) close(ctx context.Context, closeFn func() error) error {
	if ctx == nil {
		ctx = context.Background()
	}
	t.mu.Lock()
	attempt := t.current
	if attempt == nil || (physicalCloseDone(attempt.done) && attempt.err != nil) {
		attempt = &physicalCloseAttempt{done: make(chan struct{})}
		t.current = attempt
		go func() {
			attempt.err = closeFn()
			close(attempt.done)
		}()
	}
	t.mu.Unlock()
	select {
	case <-attempt.done:
		return attempt.err
	case <-ctx.Done():
		select {
		case <-attempt.done:
			return attempt.err
		default:
			return ctx.Err()
		}
	}
}

func physicalCloseDone(done <-chan struct{}) bool {
	select {
	case <-done:
		return true
	default:
		return false
	}
}

type deferredChildPipe struct {
	mu     sync.RWMutex
	reader io.ReadCloser
	writer io.WriteCloser
	closed bool
}

func (p *deferredChildPipe) bindReader(reader io.ReadCloser) {
	p.mu.Lock()
	closed := p.closed
	if !closed {
		p.reader = reader
	}
	p.mu.Unlock()
	if closed && reader != nil {
		_ = reader.Close()
	}
}

func (p *deferredChildPipe) bindWriter(writer io.WriteCloser) {
	p.mu.Lock()
	closed := p.closed
	if !closed {
		p.writer = writer
	}
	p.mu.Unlock()
	if closed && writer != nil {
		_ = writer.Close()
	}
}

func (p *deferredChildPipe) Read(b []byte) (int, error) {
	p.mu.RLock()
	reader, closed := p.reader, p.closed
	p.mu.RUnlock()
	if closed {
		return 0, errors.New("stdio pipe closed")
	}
	if reader == nil {
		return 0, errors.New("stdio pipe not started")
	}
	return reader.Read(b)
}

func (p *deferredChildPipe) Write(b []byte) (int, error) {
	p.mu.RLock()
	writer, closed := p.writer, p.closed
	p.mu.RUnlock()
	if closed {
		return 0, errors.New("stdio pipe closed")
	}
	if writer == nil {
		return 0, errors.New("stdio pipe not started")
	}
	return writer.Write(b)
}

func (p *deferredChildPipe) Close() error {
	p.mu.Lock()
	if p.closed {
		p.mu.Unlock()
		return nil
	}
	p.closed = true
	reader, writer := p.reader, p.writer
	p.mu.Unlock()
	var errs []error
	if reader != nil {
		if err := reader.Close(); err != nil && !errors.Is(err, os.ErrClosed) {
			errs = append(errs, err)
		}
	}
	if writer != nil {
		if err := writer.Close(); err != nil && !errors.Is(err, os.ErrClosed) {
			errs = append(errs, err)
		}
	}
	return errors.Join(errs...)
}
