package mcpclient

import (
	"errors"
	"sync"
)

var ErrMultiplexedMemoryBudgetExceeded = errors.New("multiplexed request memory budget exhausted")

// Accounted retained payload bytes, not a Go heap or RSS limit.
const multiplexedMemoryBudgetBytes int64 = 64 * 1024 * 1024

type multiplexedMemoryBudget struct {
	mu                sync.Mutex
	limit, used, peak int64
}

type multiplexedMemoryReservation struct {
	budget *multiplexedMemoryBudget
	bytes  int64
	once   sync.Once
}

func newMultiplexedMemoryBudget(limit int64) *multiplexedMemoryBudget {
	if limit < 0 {
		panic("negative multiplexer memory budget")
	}
	return &multiplexedMemoryBudget{limit: limit}
}

// tryReserve never waits for capacity. The lease belongs to the retained
// object, not the generation that allocated it.
func (b *multiplexedMemoryBudget) tryReserve(n int64) (*multiplexedMemoryReservation, bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if n < 0 || n > b.limit-b.used {
		return nil, false
	}
	b.used += n
	if b.used > b.peak {
		b.peak = b.used
	}
	return &multiplexedMemoryReservation{budget: b, bytes: n}, true
}

func (r *multiplexedMemoryReservation) release() {
	if r == nil {
		return
	}
	r.once.Do(func() {
		b := r.budget
		b.mu.Lock()
		defer b.mu.Unlock()
		b.used -= r.bytes
	})
}

func (b *multiplexedMemoryBudget) snapshot() (used, peak, limit int64) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.used, b.peak, b.limit
}

// resizeBeforeTransfer adjusts an exclusively owned, unpublished lease.
// The caller must not race release or publish the lease until this returns.
func (r *multiplexedMemoryReservation) resizeBeforeTransfer(n int64) bool {
	b := r.budget
	b.mu.Lock()
	defer b.mu.Unlock()
	if n < 0 || n-r.bytes > b.limit-b.used {
		return false
	}
	b.used += n - r.bytes
	r.bytes = n
	if b.used > b.peak {
		b.peak = b.used
	}
	return true
}
