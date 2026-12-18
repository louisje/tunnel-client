package mcpclient

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/openai/tunnel-client/pkg/tunnelctx"
	"io"
	"log/slog"
	"sync"
	"sync/atomic"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const multiplexedResponseLimit = 16 * 1024 * 1024

// multiplexedRouter owns exactly one physical connection. It is deliberately
// not wired into the dispatcher until lifecycle and notification policy land.
type multiplexedRouter struct {
	observation                *ProtocolObservation
	observationGeneration      string
	consumerMu                 sync.Mutex
	consumerDone               chan struct{}
	consumerClosed             bool
	logSlot                    chan struct{}
	requireInit                bool
	rejectExternalCancellation bool
	history                    *multiplexedHistory
	shimInitialized            bool
	initParams                 []byte
	initOwner                  string
	initResult                 []byte
	initState                  uint8 // 0=new, 1=in flight, 2=awaiting initialized, 3=ready
	conn                       mcp.Connection
	ctx                        context.Context
	cancel                     context.CancelFunc
	mu                         sync.Mutex
	pending                    map[jsonrpc.ID]*multiplexedPending
	next                       uint64
	limit                      int
	terminal                   error
	done                       chan struct{}
	idle                       chan *jsonrpc.Request
	writeSlot                  chan struct{}
	handles                    chan struct{}
	closeOnce                  sync.Once
	retired                    atomic.Bool
	notificationDrops          uint64
	idleReceived               uint64
	idleDequeued               uint64
	idleLogged                 uint64
}

type multiplexedPending struct {
	observationToken protocolObservationToken
	method           string
	sent             bool
	warningPending   bool
	owner            string
	original         jsonrpc.ID
	result           chan *jsonrpc.Response
	notifications    chan *jsonrpc.Request
	progressToken    json.RawMessage
}

func newMultiplexedRouter(parent context.Context, conn mcp.Connection, limit int) *multiplexedRouter {
	return newConfiguredMultiplexedRouter(parent, conn, limit, nil)
}

func newConfiguredMultiplexedRouter(parent context.Context, conn mcp.Connection, limit int, configure func(*multiplexedRouter)) *multiplexedRouter {
	if limit < 1 {
		limit = 1
	}
	ctx, cancel := context.WithCancel(parent)
	r := &multiplexedRouter{history: newMultiplexedHistory(multiplexedHistoryLimit), conn: conn, ctx: ctx, cancel: cancel, pending: make(map[jsonrpc.ID]*multiplexedPending), limit: limit, done: make(chan struct{}), idle: make(chan *jsonrpc.Request, limit), writeSlot: make(chan struct{}, 1)}
	r.logSlot = make(chan struct{}, 1)
	r.handles = make(chan struct{}, limit+1)
	if configure != nil {
		configure(r)
	}
	go r.readLoop()
	// Closing the physical connection unblocks a pipe write even when the SDK
	// cannot interrupt it with a context.
	go func() { <-ctx.Done(); r.closePhysical() }()
	return r
}

func (r *multiplexedRouter) closePhysical() { r.closeOnce.Do(func() { _ = r.conn.Close() }) }
func (r *multiplexedRouter) Close() {
	r.retired.Store(true)
	r.cancel()
	r.closePhysical()
	<-r.done
	r.consumerMu.Lock()
	r.consumerClosed = true
	done := r.consumerDone
	r.consumerMu.Unlock()
	if done != nil {
		<-done
	}
}
func (r *multiplexedRouter) startLocalConsumer(logger *slog.Logger) {
	r.consumerMu.Lock()
	defer r.consumerMu.Unlock()
	if r.consumerClosed || r.consumerDone != nil || logger == nil || r.ctx.Err() != nil {
		return
	}
	done := make(chan struct{})
	r.consumerDone = done
	go func() { defer close(done); r.consumeLocalNotifications(logger) }()
}

func (r *multiplexedRouter) readLoop() {
	defer close(r.done)
	defer r.cancel()
	for {
		msg, err := r.conn.Read(r.ctx)
		if err != nil {
			r.retired.Store(true)
			r.mu.Lock()
			r.terminal = err
			if r.observation != nil {
				for _, p := range r.pending {
					if p.sent {
						r.observation.failed(p.observationToken, "stdio_connection_closed", false)
					}
				}
			}
			clear(r.pending)
			r.mu.Unlock()
			return
		}
		switch m := msg.(type) {
		case *jsonrpc.Response:
			r.mu.Lock()
			p := r.pending[m.ID]
			if p != nil {
				delete(r.pending, m.ID)
				oversized := len(m.Result) > multiplexedResponseLimit
				if !oversized {
					encoded, encodeErr := jsonrpc.EncodeMessage(m)
					oversized = encodeErr != nil || len(encoded) > multiplexedResponseLimit
				}
				if oversized {
					m = &jsonrpc.Response{ID: m.ID, Error: errors.New("multiplexed response exceeds mailbox size limit")}
				}
				r.observation.response(p.observationToken, m)
				if r.requireInit && p.method == "initialize" {
					if m.Error == nil {
						r.initState = 2
						r.initResult = append([]byte(nil), m.Result...)
					} else {
						r.initState = 0
					}
				}
				restored := *m
				restored.ID = p.original
				p.result <- &restored
			}
			r.mu.Unlock()
		case *jsonrpc.Request:
			r.routeNotification(m)
		}
	}
}

func (r *multiplexedRouter) begin(ctx context.Context, req *jsonrpc.Request) (jsonrpc.ID, *multiplexedPending, error) {
	var zero jsonrpc.ID
	if req == nil || !req.ID.IsValid() {
		return zero, nil, errors.New("multiplexer requires request ID")
	}
	if err := ctx.Err(); err != nil {
		return zero, nil, err
	}
	r.mu.Lock()
	if r.ctx.Err() != nil {
		r.mu.Unlock()
		return zero, nil, io.ErrClosedPipe
	}
	if len(r.pending) >= r.limit {
		r.mu.Unlock()
		return zero, nil, errors.New("multiplexer pending limit reached")
	}
	if r.next == ^uint64(0) {
		r.mu.Unlock()
		return zero, nil, errors.New("multiplexer ID space exhausted")
	}
	if r.requireInit {
		if req.Method == "initialize" {
			if r.initState == 3 && r.initOwner != "" && r.initOwner == muxOwner(ctx) && string(r.initParams) == string(req.Params) {
				p := &multiplexedPending{method: req.Method, original: req.ID, result: make(chan *jsonrpc.Response, 1)}
				p.result <- &jsonrpc.Response{ID: req.ID, Result: append([]byte(nil), r.initResult...)}
				r.mu.Unlock()
				return zero, p, nil
			}
			if r.initState != 0 {
				r.mu.Unlock()
				return zero, nil, errors.New("initialize already started")
			}
			r.initState = 1
			r.initOwner = muxOwner(ctx)
			r.initParams = append([]byte(nil), req.Params...)
		} else if req.Method != "ping" && req.Method != "server/discover" && !isSelfContainedMCPRequest(req) && r.initState != 3 {
			r.mu.Unlock()
			return zero, nil, errors.New("MCP initialization required")
		}
	}
	r.next++
	id, err := jsonrpc.MakeID(fmt.Sprintf("mux-%d", r.next))
	if err != nil {
		r.mu.Unlock()
		return zero, nil, err
	}
	p := &multiplexedPending{method: req.Method, owner: muxOwner(ctx), original: req.ID, result: make(chan *jsonrpc.Response, 1)}
	p.notifications = make(chan *jsonrpc.Request, 8)
	copyReq := *req
	copyReq.ID = id
	p.progressToken = rewriteProgressToken(&copyReq, id)
	r.history.reserve(p.owner, p.original)
	r.pending[id] = p
	r.mu.Unlock()
	if err = r.writeChecked(ctx, &copyReq, func() error {
		r.mu.Lock()
		defer r.mu.Unlock()
		if r.pending[id] != p {
			return context.Canceled
		}
		p.sent = true
		version, _ := selfContainedMCPRequestVersion(req)
		p.observationToken = r.observation.requestWritten(r.observationGeneration, req, version)
		return nil
	}); err != nil {
		r.retireWithReason(id, "stdio_write_failed")
		return zero, nil, err
	}
	return id, p, nil
}

func (r *multiplexedRouter) retire(id jsonrpc.ID) {
	r.retireWithReason(id, "discovery_response_deadline")
}

func (r *multiplexedRouter) retireWithReason(id jsonrpc.ID, reason string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if p := r.pending[id]; p != nil {
		if p.sent && r.observation != nil {
			r.observation.failed(p.observationToken, reason, false)
		}
		if r.requireInit && p.method == "initialize" {
			r.cancel()
		}
	}
	delete(r.pending, id)
}

func (r *multiplexedRouter) write(ctx context.Context, msg jsonrpc.Message) error {
	return r.writeChecked(ctx, msg, nil)
}

func (r *multiplexedRouter) writeChecked(ctx context.Context, msg jsonrpc.Message, before func() error) error {
	select {
	case r.writeSlot <- struct{}{}:
	case <-ctx.Done():
		return ctx.Err()
	case <-r.ctx.Done():
		return io.ErrClosedPipe
	}
	defer func() { <-r.writeSlot }()
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := r.ctx.Err(); err != nil {
		return io.ErrClosedPipe
	}
	if before != nil {
		if err := before(); err != nil {
			return err
		}
	}
	// Once a physical write starts, cancellation makes frame integrity
	// uncertain. Fail the generation rather than reuse a possibly partial frame.
	stop := context.AfterFunc(ctx, r.cancel)
	err := r.conn.Write(r.ctx, msg)
	if !stop() || err != nil {
		r.cancel()
		if ctx.Err() != nil {
			return ctx.Err()
		}
	}
	return err
}

func (r *multiplexedRouter) await(ctx context.Context, p *multiplexedPending) (*jsonrpc.Response, error) {
	select {
	case resp := <-p.result:
		return resp, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-r.done:
		select {
		case resp := <-p.result:
			return resp, nil
		default:
		}
		r.mu.Lock()
		err := r.terminal
		r.mu.Unlock()
		if err == nil {
			err = io.ErrClosedPipe
		}
		return nil, err
	}
}

func (r *multiplexedRouter) call(ctx context.Context, req *jsonrpc.Request) (*jsonrpc.Response, error) {
	id, p, err := r.begin(ctx, req)
	if err != nil {
		return nil, err
	}
	defer r.retire(id)
	return r.await(ctx, p)
}

// cancelRequest only accepts an unambiguous, trusted session owner.
func (r *multiplexedRouter) cancelRequest(ctx context.Context, req *jsonrpc.Request) error {
	if req == nil || req.ID.IsValid() || req.Method != "notifications/cancelled" {
		return errors.New("invalid cancellation notification")
	}
	if r.rejectExternalCancellation {
		return errUnverifiedCancellationIdentity
	}
	owner := muxOwner(ctx)
	if owner == "" {
		return errors.New("cancellation requires trusted session")
	}
	var params map[string]json.RawMessage
	if err := json.Unmarshal(req.Params, &params); err != nil {
		return err
	}
	raw, ok := params["requestId"]
	if !ok {
		return errors.New("missing cancellation requestId")
	}
	decoded, err := jsonrpc.DecodeMessage(append(append([]byte(`{"jsonrpc":"2.0","method":"ping","id":`), raw...), '}'))
	if err != nil {
		return err
	}
	decodedReq, ok := decoded.(*jsonrpc.Request)
	if !ok || !decodedReq.ID.IsValid() {
		return errors.New("invalid cancellation requestId")
	}
	id := decodedReq.ID
	r.mu.Lock()
	if !r.history.unambiguous(owner, id) {
		r.mu.Unlock()
		return errors.New("cancellation identity reused or untracked")
	}
	var target jsonrpc.ID
	count := 0
	for key, p := range r.pending {
		if p.owner == owner && p.original == id {
			if !p.sent {
				r.mu.Unlock()
				return errors.New("cancellation target not yet written")
			}
			target = key
			count++
		}
	}
	r.mu.Unlock()
	if count != 1 {
		return errors.New("cancellation target absent or ambiguous")
	}
	// Encode the downstream ID using the SDK's JSON-RPC encoder.
	encoded, err := jsonrpc.EncodeMessage(&jsonrpc.Request{ID: target, Method: "ping"})
	if err != nil {
		return err
	}
	var envelope map[string]json.RawMessage
	if err = json.Unmarshal(encoded, &envelope); err != nil {
		return err
	}
	params["requestId"] = envelope["id"]
	payload, err := json.Marshal(params)
	if err != nil {
		return err
	}
	copyReq := *req
	copyReq.Params = payload
	return r.writeChecked(ctx, &copyReq, func() error {
		r.mu.Lock()
		defer r.mu.Unlock()
		p := r.pending[target]
		if p == nil || !p.sent || p.owner != owner || p.original != id || !r.history.unambiguous(owner, id) {
			return context.Canceled
		}
		return nil
	})
}

func muxOwner(ctx context.Context) string {
	owner, _ := tunnelctx.SessionIDFromContext(ctx)
	return owner
}

func (r *multiplexedRouter) initialized(ctx context.Context, req *jsonrpc.Request) error {
	r.mu.Lock()
	if r.requireInit && r.initState == 3 {
		r.mu.Unlock()
		return nil
	}
	if !r.requireInit || r.initState != 2 {
		r.mu.Unlock()
		return errors.New("unexpected initialized notification")
	}
	// Reserve transition; operational calls remain blocked until write succeeds.
	r.initState = 4
	r.mu.Unlock()
	if err := r.write(ctx, req); err != nil {
		r.cancel()
		return err
	}
	r.mu.Lock()
	r.initState = 3
	r.mu.Unlock()
	return nil
}
