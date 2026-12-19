package mcpclient

import (
	"context"
	"log/slog"
	"sync"
)

const stdioLifecycleLogCapacity = 32

type stdioLifecycleLogEntry struct {
	level   slog.Level
	message string
	attrs   []any
}

// One lazy worker per transport, shared across all child generations.
// A blocked handler can retain that worker, but cannot block lifecycle
// operations or cause replacement workers to accumulate.
type stdioLifecycleLogger struct {
	mu      sync.Mutex
	queue   chan stdioLifecycleLogEntry
	done    chan struct{}
	closed  bool
	dropped uint64
}

func (l *stdioLifecycleLogger) enqueue(logger *slog.Logger, level slog.Level, message string, attrs ...any) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.closed {
		return
	}
	if l.queue == nil {
		l.queue = make(chan stdioLifecycleLogEntry, stdioLifecycleLogCapacity)
		l.done = make(chan struct{})
		queue, done := l.queue, l.done
		go func() {
			defer close(done)
			for entry := range queue {
				logger.Log(context.Background(), entry.level, entry.message, entry.attrs...)
			}
		}()
	}
	select {
	case l.queue <- stdioLifecycleLogEntry{level, message, append([]any(nil), attrs...)}:
	default:
		l.dropped++
	}
}

// Never join a handler that may be permanently blocked. Discard queued
// diagnostics and prevent late callbacks from starting another worker.
func (l *stdioLifecycleLogger) close() {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.closed {
		return
	}
	l.closed = true
	if l.queue != nil {
		close(l.queue)
		for range l.queue {
		}
	}
}
