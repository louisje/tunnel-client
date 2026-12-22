package mcpclient

import (
	"crypto/sha256"
	"encoding/binary"
	"sync"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

const multiplexedHistoryLimit = 65536
const multiplexedHistoryEntryBytes int64 = 33 // digest + ambiguity flag; not map/heap overhead

type multiplexedHistoryKey [32]byte

func historyKey(owner string, id jsonrpc.ID) multiplexedHistoryKey {
	h := sha256.New()
	var size [8]byte
	binary.BigEndian.PutUint64(size[:], uint64(len(owner)))
	h.Write(size[:])
	h.Write([]byte(owner))
	encoded, _ := jsonrpc.EncodeMessage(&jsonrpc.Request{ID: id, Method: "ping"})
	h.Write(encoded)
	var key multiplexedHistoryKey
	copy(key[:], h.Sum(nil))
	return key
}

// Never evict: a reused identity cannot safely be cancelled without an
// upstream incarnation token. Overflow disables cancellation for new keys.
type multiplexedHistory struct {
	mu     sync.Mutex
	seen   map[multiplexedHistoryKey]bool
	limit  int
	budget *multiplexedMemoryBudget
	leases []*multiplexedMemoryReservation
	sealed bool
	closed bool
}

func newMultiplexedHistory(limit int) *multiplexedHistory {
	return &multiplexedHistory{seen: make(map[multiplexedHistoryKey]bool), limit: limit}
}

func (h *multiplexedHistory) reserve(owner string, id jsonrpc.ID) bool {
	if owner == "" {
		return false
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed {
		return false
	}
	key := historyKey(owner, id)
	if _, ok := h.seen[key]; ok {
		h.seen[key] = false
		return false
	}
	if h.sealed || len(h.seen) >= h.limit {
		h.sealed = true
		return false
	}
	if h.budget != nil {
		lease, ok := h.budget.tryReserve(multiplexedHistoryEntryBytes)
		if !ok {
			h.sealed = true
			return false
		}
		h.leases = append(h.leases, lease)
	}
	h.seen[key] = true
	return true
}

func (h *multiplexedHistory) unambiguous(owner string, id jsonrpc.ID) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return !h.closed && h.seen[historyKey(owner, id)]
}

// Close belongs to the manager (or standalone router), never a shared generation.
func (h *multiplexedHistory) Close() {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.closed = true
	h.sealed = true
	h.seen = nil
	for _, lease := range h.leases {
		lease.release()
	}
	h.leases = nil
}
