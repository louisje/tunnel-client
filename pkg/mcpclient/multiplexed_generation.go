package mcpclient

import (
	"context"
	"errors"
	"sync"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// Owns isolated router generations. Replacement never replays pending calls.
// Production child-loss callback and restart integration are separate work.
type multiplexedGenerationManager struct {
	observation                *ProtocolObservation
	observationGeneration      string
	mu                         sync.Mutex
	generation                 uint64
	history                    *multiplexedHistory
	budget                     *multiplexedMemoryBudget
	logSlot                    chan struct{}
	handles                    chan struct{}
	router                     *multiplexedRouter
	closed                     bool
	requireInit                bool
	rejectExternalCancellation bool
	shimInitialized            bool
}

func (m *multiplexedGenerationManager) replace(ctx context.Context, generation uint64, conn mcp.Connection, limit int) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closed || generation <= m.generation {
		_ = conn.Close()
		return errors.New("stale multiplexer generation")
	}
	if m.router != nil {
		m.router.Close()
	}
	if m.budget == nil {
		m.budget = newMultiplexedMemoryBudget(multiplexedMemoryBudgetBytes)
	}
	if m.history == nil {
		m.history = newMultiplexedHistory(multiplexedHistoryLimit)
	}
	if m.generation == 0 {
		m.history.budget = m.budget
	}
	if m.logSlot == nil {
		m.logSlot = make(chan struct{}, 1)
	}
	if m.handles == nil {
		m.handles = make(chan struct{}, max(1, limit)+1)
	}
	m.router = newConfiguredMultiplexedRouter(ctx, conn, limit, func(r *multiplexedRouter) {
		r.observation = m.observation
		r.observationGeneration = m.observationGeneration
		r.history = m.history
		r.ownsHistory = false
		r.budget = m.budget
		r.logSlot = m.logSlot
		r.handles = m.handles
		r.requireInit = m.requireInit
		r.rejectExternalCancellation = m.rejectExternalCancellation
		r.shimInitialized = m.shimInitialized
	})
	m.generation = generation
	return nil
}

func (m *multiplexedGenerationManager) Connect(ctx context.Context) (ForwardingConnection, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closed || m.router == nil {
		return nil, errors.New("no active multiplexer generation")
	}
	return (&multiplexedForwardingTransport{router: m.router}).Connect(ctx)
}

func (m *multiplexedGenerationManager) Close() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.closed = true
	if m.router != nil {
		m.router.Close()
		m.router = nil
	}
	if m.history != nil {
		m.history.Close()
	}
}

// Uses the dispatcher's existing cancellation control path.
func (m *multiplexedGenerationManager) ConnectCancellationNotification(ctx context.Context) (ForwardingConnection, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closed || m.router == nil {
		return nil, errors.New("no active multiplexer generation")
	}
	return (&multiplexedForwardingTransport{router: m.router}).Connect(ctx)
}

// Fence a lost child only if it still owns the current generation.
func (m *multiplexedGenerationManager) childLost(generation uint64) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.generation == generation && m.router != nil {
		m.router.Close()
		m.router = nil
	}
}
