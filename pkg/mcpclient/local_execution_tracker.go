package mcpclient

import (
	"context"
	"errors"
	"sync"
)

// ExecutionPoll is bound by trusted local code to the originating endpoint.
// It must return only a status for the bound execution, never another identity.
type ExecutionPoll func(context.Context, string) (string, error)

type trackedExecution struct {
	polling      bool
	conversation string
	poll         ExecutionPoll
	resolved     bool
}

// LocalExecutionTracker reconciles notifications and explicit polling. It is
// experimental and never dispatches hosted requests. Bindings are scoped to
// one physical generation. The caller owns the polling endpoint identity.
type LocalExecutionTracker struct {
	mu         sync.Mutex
	receiver   *ExecutionReceiver
	generation uint64
	closed     bool
	records    map[string]*trackedExecution
}

func NewLocalExecutionTracker(generation uint64) (*LocalExecutionTracker, error) {
	r, err := NewExecutionReceiver(generation)
	if err != nil {
		return nil, err
	}
	return &LocalExecutionTracker{receiver: r, generation: generation, records: make(map[string]*trackedExecution)}, nil
}
func (t *LocalExecutionTracker) Receiver() *ExecutionReceiver { return t.receiver }
func (t *LocalExecutionTracker) Bind(g uint64, conversation, execution string, poll ExecutionPoll) error {
	if poll == nil {
		return errors.New("trusted polling endpoint required")
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.closed || g != t.generation {
		return errors.New("stale tracker generation")
	}
	if err := t.receiver.Bind(g, conversation, execution); err != nil {
		return err
	}
	t.records[execution] = &trackedExecution{conversation: conversation, poll: poll}
	return nil
}

// Drain returns each terminal result at most once. Poll and Drain share the
// same resolution state, so a late notification cannot duplicate a poll.
func (t *LocalExecutionTracker) Drain() []ExecutionNotice {
	t.mu.Lock()
	defer t.mu.Unlock()
	var out []ExecutionNotice
	for {
		n, ok := t.receiver.Pop()
		if !ok {
			return out
		}
		r := t.records[n.Execution]
		if !t.closed && n.Generation == t.generation && r != nil && r.conversation == n.Conversation && !r.resolved {
			r.resolved = true
			out = append(out, n)
		}
	}
}

// Poll performs an explicit fallback against the endpoint captured at Bind.
// A generation change while the call is in flight invalidates its result.
func (t *LocalExecutionTracker) Poll(ctx context.Context, g uint64, conversation, execution string) (ExecutionNotice, bool, error) {
	if err := ctx.Err(); err != nil {
		return ExecutionNotice{}, false, err
	}
	t.mu.Lock()
	r := t.records[execution]
	if t.closed || g != t.generation || r == nil || r.conversation != conversation {
		t.mu.Unlock()
		return ExecutionNotice{}, false, errors.New("unbound execution")
	}
	if r.resolved {
		t.mu.Unlock()
		return ExecutionNotice{}, false, nil
	}
	if r.polling {
		t.mu.Unlock()
		return ExecutionNotice{}, false, errors.New("poll already in progress")
	}
	r.polling = true
	poll := r.poll
	t.mu.Unlock()
	status, err := poll(ctx, execution)
	t.mu.Lock()
	defer t.mu.Unlock()
	r.polling = false
	if err != nil {
		return ExecutionNotice{}, false, err
	}
	if err := ctx.Err(); err != nil {
		return ExecutionNotice{}, false, err
	}
	if t.closed || g != t.generation || t.records[execution] != r {
		return ExecutionNotice{}, false, errors.New("stale polling result")
	}
	if r.resolved {
		return ExecutionNotice{}, false, nil
	}
	if status == "starting" || status == "running" || status == "cancelling" {
		return ExecutionNotice{}, false, nil
	}
	if status != "completed" && status != "failed" && status != "cancelled" {
		return ExecutionNotice{}, false, errors.New("invalid execution status")
	}
	r.resolved = true
	return ExecutionNotice{Conversation: conversation, Execution: execution, Generation: g, Status: status}, true, nil
}

// Release retires the binding; the receiver retains a bounded tombstone.
func (t *LocalExecutionTracker) Release(g uint64, conversation, execution string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	r := t.records[execution]
	if g != t.generation || r == nil || r.conversation != conversation {
		return
	}
	t.receiver.Release(g, conversation, execution)
	delete(t.records, execution)
}

// Disconnect preserves scoped polling for this generation. Advance discards
// all old bindings and never replays or silently rebinds executions.
func (t *LocalExecutionTracker) Disconnect(g uint64) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if g == t.generation {
		t.receiver.Disconnect(g)
	}
}
func (t *LocalExecutionTracker) Advance(g uint64) error {
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.closed {
		return errors.New("tracker closed")
	}
	if err := t.receiver.Advance(g); err != nil {
		return err
	}
	t.generation = g
	clear(t.records)
	return nil
}
func (t *LocalExecutionTracker) Close() {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.closed = true
	t.receiver.Disconnect(t.generation)
	clear(t.records)
}
