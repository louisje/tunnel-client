package mcpclient

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"sync"
	"unicode/utf8"
)

const executionNotificationMethod = "notifications/terminal-toolkit/execution"
const receiverIDLimit = 128
const receiverBindingLimit = 256
const receiverQueueLimit = 64

// ExecutionNotice contains only local routing identifiers and a terminal status.
// It deliberately carries no command, output, credentials or hosted request ID.
type ExecutionNotice struct {
	Conversation string `json:"conversation"`
	Execution    string `json:"execution"`
	Generation   uint64 `json:"generation"`
	Status       string `json:"status"`
}

// ExecutionReceiver is an opt-in local receiver. Bindings must be established
// by trusted local code before a notification can be accepted.
type ExecutionReceiver struct {
	mu         sync.Mutex
	generation uint64
	active     bool
	bindings   map[string]receiverBinding
	queue      []queuedExecutionNotice
	budget     *multiplexedMemoryBudget
}
type queuedExecutionNotice struct {
	notice ExecutionNotice
	lease  *multiplexedMemoryReservation
}

type receiverBinding struct {
	conversation string
	delivered    bool
	retired      bool
}

// NewExecutionReceiver creates a receiver for one physical generation.
func NewExecutionReceiver(generation uint64) (*ExecutionReceiver, error) {
	if generation == 0 {
		return nil, errors.New("generation required")
	}
	return &ExecutionReceiver{generation: generation, active: true, budget: newMultiplexedMemoryBudget(multiplexedMemoryBudgetBytes), bindings: make(map[string]receiverBinding)}, nil
}
func validReceiverID(s string) bool {
	if len(s) == 0 || len(s) > receiverIDLimit || !utf8.ValidString(s) {
		return false
	}
	for _, c := range s {
		if c < 0x21 || c > 0x7e {
			return false
		}
	}
	return true
}

// Bind reserves a local execution identity. Execution IDs must be unique in
// the generation. The caller must release the binding when no longer needed.
func (r *ExecutionReceiver) Bind(generation uint64, conversation, execution string) error {
	if !validReceiverID(conversation) || !validReceiverID(execution) {
		return errors.New("invalid local identity")
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if generation != r.generation || !r.active {
		return errors.New("stale generation")
	}
	if _, exists := r.bindings[execution]; exists {
		return errors.New("execution already bound")
	}
	if len(r.bindings) >= receiverBindingLimit {
		return errors.New("binding capacity exhausted")
	}
	r.bindings[execution] = receiverBinding{conversation: conversation}
	return nil
}

// Release retires the matching binding. Its bounded tombstone prevents ID
// reuse within this generation and is discarded on Advance.
func (r *ExecutionReceiver) Release(generation uint64, conversation, execution string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b, ok := r.bindings[execution]
	if generation != r.generation || !ok || b.conversation != conversation {
		return
	}
	b.retired = true
	r.bindings[execution] = b
	q := r.queue[:0]
	for _, n := range r.queue {
		if n.notice.Execution != execution {
			q = append(q, n)
		} else {
			n.lease.release()
		}
	}
	clear(r.queue[len(q):])
	r.queue = q
}

// Advance retires all bindings and queued notices on physical replacement.
// A stale disconnect cannot retire a newer generation.
func (r *ExecutionReceiver) Advance(generation uint64) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	if generation <= r.generation {
		return errors.New("generation must increase")
	}
	r.generation = generation
	r.active = true
	r.bindings = make(map[string]receiverBinding)
	for _, n := range r.queue {
		n.lease.release()
	}
	clear(r.queue)
	r.queue = nil
	return nil
}

// Disconnect fences a lost physical generation. A late disconnect cannot
// affect a replacement. Advance is required before accepting new bindings.
func (r *ExecutionReceiver) Disconnect(generation uint64) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if generation != r.generation {
		return
	}
	r.active = false
	clear(r.bindings)
	for _, n := range r.queue {
		n.lease.release()
	}
	clear(r.queue)
	r.queue = nil
}

// Receive validates a notification against the router's captured generation.
// It never waits for a consumer. A full queue does not mark the event delivered.
func (r *ExecutionReceiver) Receive(routerGeneration uint64, params json.RawMessage) bool {
	return r.receive(routerGeneration, params, r.budget)
}

// The router transfers the retained notification's lease to the receiver.
// Standalone receivers use their own bounded budget.
func (r *ExecutionReceiver) receive(routerGeneration uint64, params json.RawMessage, budget *multiplexedMemoryBudget) bool {
	if len(params) > 1024 || len(params) == 0 {
		return false
	}
	// Reject duplicate and unknown fields, trailing values, and non-object input.
	dec := json.NewDecoder(bytes.NewReader(params))
	tok, err := dec.Token()
	if err != nil || tok != json.Delim('{') {
		return false
	}
	seen := map[string]bool{}
	for dec.More() {
		k, e := dec.Token()
		if e != nil {
			return false
		}
		key, ok := k.(string)
		if !ok || seen[key] || (key != "conversation" && key != "execution" && key != "generation" && key != "status") {
			return false
		}
		seen[key] = true
		var raw json.RawMessage
		if dec.Decode(&raw) != nil {
			return false
		}
	}
	if _, err = dec.Token(); err != nil {
		return false
	}
	if _, err = dec.Token(); err != io.EOF || len(seen) != 4 {
		return false
	}
	var n ExecutionNotice
	if json.Unmarshal(params, &n) != nil || !validReceiverID(n.Conversation) || !validReceiverID(n.Execution) || (n.Status != "completed" && n.Status != "failed" && n.Status != "cancelled") {
		return false
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	b, ok := r.bindings[n.Execution]
	if !r.active || b.retired || routerGeneration != r.generation || n.Generation != r.generation || !ok || b.conversation != n.Conversation || b.delivered || len(r.queue) >= receiverQueueLimit {
		return false
	}
	if budget == nil {
		return false
	}
	lease, ok := budget.tryReserve(int64(len(params)))
	if !ok {
		return false
	}
	b.delivered = true
	r.bindings[n.Execution] = b
	r.queue = append(r.queue, queuedExecutionNotice{notice: n, lease: lease})
	return true
}

// Pop removes one notice without blocking. Consumers must still check their
// local conversation ownership before acting on a notice.
func (r *ExecutionReceiver) Pop() (ExecutionNotice, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.queue) == 0 {
		return ExecutionNotice{}, false
	}
	n := r.queue[0]
	n.lease.release()
	copy(r.queue, r.queue[1:])
	r.queue[len(r.queue)-1] = queuedExecutionNotice{}
	r.queue = r.queue[:len(r.queue)-1]
	return n.notice, true
}
