package mcpclient

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"sync"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

// Experimental adapter for one physical generation. The owner must close it;
// it is not yet a production transport factory or initialization manager.
type multiplexedForwardingTransport struct{ router *multiplexedRouter }

var _ ForwardingTransport = (*multiplexedForwardingTransport)(nil)
var _ ForwardingConnection = (*multiplexedForwardingConnection)(nil)
var _ ResponseDeadlineRetiringConnection = (*multiplexedForwardingConnection)(nil)
var _ CompletedResponsePreservingConnection = (*multiplexedForwardingConnection)(nil)

// ErrNoncancelableOwnerContext indicates that a multiplexed logical owner
// cannot signal the end of its lifetime.
var ErrNoncancelableOwnerContext = errors.New("multiplexed logical connection requires a cancelable owner context")

func validateMultiplexedOwner(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if ctx.Done() == nil {
		return ErrNoncancelableOwnerContext
	}
	return nil
}

func (t *multiplexedForwardingTransport) Connect(ctx context.Context) (ForwardingConnection, error) {
	if err := validateMultiplexedOwner(ctx); err != nil {
		return nil, err
	}
	if t.router.ctx.Err() != nil {
		return nil, io.ErrClosedPipe
	}
	select {
	case t.router.handles <- struct{}{}:
	default:
		return nil, errors.New("multiplexer logical connection limit reached")
	}
	life, cancel := context.WithCancel(t.router.ctx)
	c := &multiplexedForwardingConnection{router: t.router, closed: make(chan struct{}), life: life, cancel: cancel}
	ready := make(chan struct{})
	c.stopOwner = context.AfterFunc(ctx, func() { <-ready; _ = c.Close() })
	close(ready)
	return c, nil
}

type multiplexedForwardingConnection struct {
	stopOwner    func() bool
	life         context.Context
	cancel       context.CancelFunc
	router       *multiplexedRouter
	mu           sync.Mutex
	closed       chan struct{}
	once         sync.Once
	started      bool
	retired      bool
	reading      bool
	delivered    bool
	id           jsonrpc.ID
	pending      *multiplexedPending
	requestLease *multiplexedMemoryReservation
	writing      bool
}

func (c *multiplexedForwardingConnection) Write(ctx context.Context, _ http.Header, msg jsonrpc.Message) (ForwardingWriteResult, error) {
	var result ForwardingWriteResult
	req, ok := msg.(*jsonrpc.Request)
	if !ok || (!req.ID.IsValid() && req.Method != initializedNotificationMethod && req.Method != "notifications/cancelled") {
		return result, errors.New("experimental multiplexer accepts calls only")
	}
	c.mu.Lock()
	select {
	case <-c.closed:
		c.mu.Unlock()
		return result, io.ErrClosedPipe
	default:
	}
	if c.started {
		c.mu.Unlock()
		return result, errors.New("logical connection already used")
	}
	c.started = true
	// Reserve before rewriting Params or inserting a pending entry. Charge
	// raw ID bytes and two Params copies (original and rewritten/token).
	n := multiplexedRequestBytes(ctx, req)
	lease, ok := c.router.budget.tryReserve(n)
	if !ok {
		c.mu.Unlock()
		return result, ErrMultiplexedMemoryBudgetExceeded
	}
	c.requestLease = lease
	c.writing = true
	c.mu.Unlock()
	defer func() {
		c.mu.Lock()
		c.writing = false
		if c.pending == nil {
			c.releaseRequestLeaseLocked()
		}
		c.mu.Unlock()
	}()
	writeCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	stop := context.AfterFunc(c.life, cancel)
	defer stop()
	result.StartedAt = time.Now()
	if !req.ID.IsValid() {
		var err error
		if req.Method == initializedNotificationMethod {
			err = c.router.initialized(writeCtx, req)
		} else {
			err = c.router.cancelRequest(writeCtx, req)
		}
		result.CompletedAt = time.Now()
		return result, err
	}
	id, p, err := c.router.beginReserved(writeCtx, req, nil)
	result.CompletedAt = time.Now()
	if errors.Is(err, errMultiplexedInitializationRequired) {
		shimSize := multiplexedIDSize(req.ID) + int64(len(`{"jsonrpc":"2.0","id":,"error":{"code":-32002,"message":"MCP server is not initialized; send initialize and notifications/initialized before operational requests","data":{"origin":"tunnel-client","error_type":"mcp_initialization_required"}}}`))
		if shimSize > multiplexedResponseLimit {
			return result, ErrMultiplexedResponseUnrepresentable
		}
		shimLease, ok := c.router.budget.tryReserve(2 * shimSize)
		if !ok {
			return result, ErrMultiplexedMemoryBudgetExceeded
		}
		transferred := false
		defer func() {
			if !transferred {
				shimLease.release()
			}
		}()
		payload, encodeErr := json.Marshal(map[string]any{
			"jsonrpc": "2.0", "id": req.ID.Raw(),
			"error": map[string]any{
				"code":    -32002,
				"message": "MCP server is not initialized; send initialize and notifications/initialized before operational requests",
				"data":    map[string]string{"origin": "tunnel-client", "error_type": "mcp_initialization_required"},
			},
		})
		if encodeErr != nil {
			return result, encodeErr
		}
		if len(payload) > multiplexedResponseLimit {
			return result, ErrMultiplexedResponseUnrepresentable
		}
		if !shimLease.resizeBeforeTransfer(2 * int64(len(payload))) {
			return result, ErrMultiplexedMemoryBudgetExceeded
		}
		result.StatusCode = http.StatusConflict
		result.PreservedError = &PreservedMCPError{payload: payload, code: -32002, lease: shimLease}
		transferred = true
		return result, nil
	}
	if err != nil {
		return result, err
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	select {
	case <-c.closed:
		c.router.retire(id)
		c.router.discardMailbox(p)
		return result, io.ErrClosedPipe
	default:
	}
	c.id, c.pending = id, p
	return result, nil
}

func (c *multiplexedForwardingConnection) Read(ctx context.Context) (jsonrpc.Message, error) {
	c.mu.Lock()
	if c.reading || c.delivered {
		c.mu.Unlock()
		return nil, errors.New("logical response reader unavailable")
	}
	c.reading = true
	p := c.pending
	c.mu.Unlock()
	defer func() {
		c.mu.Lock()
		c.reading = false
		if c.pending == nil {
			c.router.discardMailbox(p)
		}
		c.releaseRequestLeaseLocked()
		c.mu.Unlock()
	}()
	if p == nil {
		return nil, errors.New("no pending logical request")
	}
	for {
		select {
		case <-c.closed:
			return nil, io.ErrClosedPipe
		case <-ctx.Done():
			return nil, ctx.Err()
		default:
		}
		select {
		case n, ok := <-p.notifications:
			if ok {
				c.router.releaseNotification(n)
				return n, nil
			}
		default:
		}
		select {
		case <-c.closed:
			return nil, io.ErrClosedPipe
		case <-ctx.Done():
			return nil, ctx.Err()
		case n, ok := <-p.notifications:
			if ok {
				c.router.releaseNotification(n)
				return n, nil
			}
		case resp := <-p.result:
			// Drain notifications already queued before the terminal response.
			select {
			case n, ok := <-p.notifications:
				if ok {
					p.result <- resp
					c.router.releaseNotification(n)
					return n, nil
				}
			default:
			}
			return c.completeResponse(ctx, p, resp)
		case <-c.router.done:
			select {
			case n, ok := <-p.notifications:
				if ok {
					c.router.releaseNotification(n)
					return n, nil
				}
			default:
			}
			select {
			case resp := <-p.result:
				return c.completeResponse(ctx, p, resp)
			default:
				return nil, io.ErrClosedPipe
			}
		}
	}

}

func (c *multiplexedForwardingConnection) Close() error {
	c.once.Do(func() {
		if c.stopOwner != nil {
			c.stopOwner()
		}
		c.mu.Lock()
		defer c.mu.Unlock()
		close(c.closed)
		c.cancel()
		if c.pending != nil {
			c.router.retire(c.id)
			if !c.reading {
				c.router.discardMailbox(c.pending)
			}
			c.pending = nil
		}
		c.releaseRequestLeaseLocked()
		<-c.router.handles
	})
	return nil
}

// RetireResponseDeadline retires only the logical call. IDs are never reused
// within this physical generation, so late responses cannot reach a new call.
func (c *multiplexedForwardingConnection) RetireResponseDeadline() bool {
	c.mu.Lock()
	ready := c.pending != nil || c.retired
	if ready {
		c.retired = true
	}
	c.mu.Unlock()
	if !ready {
		return false
	}
	_ = c.Close()
	return true
}

func (c *multiplexedForwardingConnection) PreserveAfterResponseCompletion() bool {
	return true
}

func (c *multiplexedForwardingConnection) completeResponse(ctx context.Context, p *multiplexedPending, resp *jsonrpc.Response) (jsonrpc.Message, error) {
	c.mu.Lock()
	c.delivered = true
	c.pending = nil
	c.mu.Unlock()
	c.router.mu.Lock()
	if resp == nil {
		c.router.mu.Unlock()
		return nil, ErrMultiplexedResponseUnrepresentable
	}
	shim := c.router.shimInitialized && p.method == "initialize" && !p.cachedInitialize && resp.Error == nil
	c.router.mu.Unlock()
	if shim {
		// A retired physical generation cannot consume an initialized
		// notification. Its already completed response remains deliverable.
		if c.router.ctx.Err() != nil {
			return resp, nil
		}
		if err := c.router.initialized(ctx, &jsonrpc.Request{Method: initializedNotificationMethod}); err != nil {
			if c.router.retired.Load() && ctx.Err() == nil {
				return resp, nil
			}
			return nil, err
		}
	}
	return resp, nil
}

func (c *multiplexedForwardingConnection) SendResponseTimeoutWarning(ctx context.Context, params json.RawMessage) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	lease, ok := c.router.budget.tryReserve(2 * int64(len(params)))
	if !ok {
		return ErrMultiplexedMemoryBudgetExceeded
	}
	defer lease.release()

	var fields map[string]json.RawMessage
	if err := json.Unmarshal(params, &fields); err != nil {
		return err
	}
	if fields == nil {
		return errors.New("invalid timeout warning params")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	c.mu.Lock()
	id, p := c.id, c.pending
	c.mu.Unlock()
	fields["requestId"], _ = json.Marshal(id.Raw())
	payload, err := json.Marshal(fields)
	if err != nil {
		return err
	}
	armed := false
	err = c.router.writeChecked(ctx, &jsonrpc.Request{Method: "notifications/tunnel/response_timeout_warning", Params: payload}, func() error {
		c.router.mu.Lock()
		defer c.router.mu.Unlock()
		if p == nil || c.router.pending[id] != p || p.warningPending {
			return context.Canceled
		}
		p.warningPending = true
		armed = true
		return nil
	})
	if err != nil && armed {
		c.router.mu.Lock()
		p.warningPending = false
		c.router.mu.Unlock()
	}
	return err
}

func (c *multiplexedForwardingConnection) releaseRequestLeaseLocked() {
	if c.writing || c.reading || c.pending != nil {
		return
	}
	c.requestLease.release()
	c.requestLease = nil
}
