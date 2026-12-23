package mcpclient

import (
	"encoding/json"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"log/slog"
	"time"
)

const multiplexedNotificationMaxBytes = 16 * 1024

func rewriteProgressToken(req *jsonrpc.Request, id jsonrpc.ID) json.RawMessage {
	var params, meta map[string]json.RawMessage
	if json.Unmarshal(req.Params, &params) != nil || json.Unmarshal(params["_meta"], &meta) != nil {
		return nil
	}
	token := meta["progressToken"]
	if len(token) == 0 {
		return nil
	}
	var v any
	if json.Unmarshal(token, &v) != nil {
		return nil
	}
	switch v.(type) {
	case string, float64:
	default:
		return nil
	}
	meta["progressToken"], _ = json.Marshal(id.Raw())
	params["_meta"], _ = json.Marshal(meta)
	req.Params, _ = json.Marshal(params)
	return token
}

func (r *multiplexedRouter) routeNotification(n *jsonrpc.Request) {
	if n.ID.IsValid() {
		return
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if n.Method == executionNotificationMethod && r.executionReceiver != nil {
		if !r.executionReceiver.receive(r.executionGeneration, n.Params, r.budget) {
			r.notificationDrops++
		}
		return
	}
	if len(n.Params) > multiplexedNotificationMaxBytes {
		r.notificationDrops++
		return
	}
	switch n.Method {
	case "notifications/tools/list_changed":
		r.observation.listChanged(r.observationGeneration)
		return
	case "notifications/progress", "notifications/tunnel/response_timeout_ack":
		var params map[string]json.RawMessage
		if json.Unmarshal(n.Params, &params) != nil {
			r.notificationDrops++
			return
		}
		field := "progressToken"
		if n.Method != "notifications/progress" {
			field = "requestId"
		}
		var token string
		if json.Unmarshal(params[field], &token) != nil {
			r.notificationDrops++
			return
		}
		id, err := jsonrpc.MakeID(token)
		if err != nil {
			r.notificationDrops++
			return
		}
		p := r.pending[id]
		if p == nil {
			r.notificationDrops++
			return
		}
		var replacement int64
		if field == "progressToken" {
			if len(p.progressToken) == 0 {
				r.notificationDrops++
				return
			}
			replacement = multiplexedRawSize(p.progressToken)
		} else {
			if !p.warningPending {
				r.notificationDrops++
				return
			}
			p.warningPending = false
			replacement = multiplexedIDSize(p.original)
		}
		lower := multiplexedRewriteSize(params, field, replacement)
		if lower > multiplexedNotificationMaxBytes || len(p.notifications) == cap(p.notifications) {
			r.notificationDrops++
			return
		}
		lease, ok := r.budget.tryReserve(int64(len(n.Method)) + lower)
		if !ok {
			r.notificationDrops++
			return
		}
		if field == "progressToken" {
			params[field] = p.progressToken
		} else {
			params[field], _ = json.Marshal(p.original.Raw())
		}
		copyN := *n
		copyN.Params, err = json.Marshal(params)
		if err != nil || len(copyN.Params) > multiplexedNotificationMaxBytes || !lease.resizeBeforeTransfer(int64(len(n.Method)+len(copyN.Params))) {
			lease.release()
			r.notificationDrops++
			return
		}
		r.publishNotificationLocked(p.notifications, &copyN, lease)
	default:
		if n.Method != "notifications/terminal-toolkit/test" && n.Method != "notifications/terminal-toolkit/execution" {
			r.notificationDrops++
			return
		}
		r.idleReceived++
		// Local mailbox only. Never attach unsolicited data to a hosted request.
		r.enqueueNotificationLocked(r.idle, &jsonrpc.Request{Method: n.Method})
	}
}

// Local consumer logs only a fixed allowlisted method, never payload or IDs.
func (r *multiplexedRouter) consumeLocalNotifications(logger *slog.Logger) {
	if logger == nil {
		return
	}
	ticker := time.NewTicker(5 * time.Second)
	defer ticker.Stop()
	var reported uint64
	for {
		select {
		case <-r.ctx.Done():
			return
		case n := <-r.idle:
			method := n.Method
			r.releaseNotification(n)
			r.mu.Lock()
			r.idleDequeued++
			r.mu.Unlock()
			r.logLocal(func() {
				logger.Info("local MCP notification", "method", method)
				r.mu.Lock()
				r.idleLogged++
				r.mu.Unlock()
			})
		case <-ticker.C:
			r.mu.Lock()
			drops := r.notificationDrops
			r.mu.Unlock()
			if drops != reported {
				count := drops - reported
				r.logLocal(func() { logger.Warn("MCP notifications dropped", "count", count) })
				reported = drops
			}
		}
	}
}

// A slog handler need not honor cancellation. Bound abandoned writes to one
// per manager across generations, and never hold shutdown hostage to a sink.
func (r *multiplexedRouter) logLocal(write func()) {
	if r.ctx.Err() != nil {
		return
	}
	select {
	case r.logSlot <- struct{}{}:
	default:
		return
	}
	done := make(chan struct{})
	slot := r.logSlot
	go func() { defer close(done); defer func() { <-slot }(); write() }()
	select {
	case <-done:
	case <-r.ctx.Done():
	}
}

func (r *multiplexedRouter) enqueueNotificationLocked(q chan *jsonrpc.Request, n *jsonrpc.Request) {
	if len(q) == cap(q) {
		r.notificationDrops++
		return
	}
	lease, ok := r.budget.tryReserve(int64(len(n.Method)) + int64(len(n.Params)))
	if !ok {
		r.notificationDrops++
		return
	}
	r.publishNotificationLocked(q, n, lease)
}
func (r *multiplexedRouter) publishNotificationLocked(q chan *jsonrpc.Request, n *jsonrpc.Request, lease *multiplexedMemoryReservation) {
	if r.notificationLeases == nil {
		r.notificationLeases = make(map[*jsonrpc.Request]*multiplexedMemoryReservation)
	}
	r.notificationLeases[n] = lease
	select {
	case q <- n:
	default:
		r.releaseNotificationLocked(n)
		r.notificationDrops++
	}
}
func (r *multiplexedRouter) releaseNotificationLocked(n *jsonrpc.Request) {
	r.notificationLeases[n].release()
	delete(r.notificationLeases, n)
}
func (r *multiplexedRouter) releaseNotification(n *jsonrpc.Request) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.releaseNotificationLocked(n)
}
func (r *multiplexedRouter) drainIdle() {
	r.mu.Lock()
	defer r.mu.Unlock()
	for {
		select {
		case n := <-r.idle:
			r.releaseNotificationLocked(n)
		default:
			return
		}
	}
}
