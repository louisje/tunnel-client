package mcpclient

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"io"
	"sync"
	"sync/atomic"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// One reader per shared physical connection. Logical cancellation only stops
// the mailbox wait; physical close stops the reader.
type serializedPersistentReader struct {
	mcp.Connection
	mu               sync.Mutex
	queue            chan persistentReaderFrame
	queuedBytes      atomic.Int64
	done             chan struct{}
	cancel           context.CancelFunc
	err              error
	active           bool
	expected         jsonrpc.ID
	idle             atomic.Uint64
	closeOnce        sync.Once
	closeErr         error
	initializeID     jsonrpc.ID
	loggingCap       bool
	loggingEnabled   bool
	loggingID        jsonrpc.ID
	loggingReply     chan bool
	loggingAttempted bool
}

type persistentReaderFrame struct {
	msg  jsonrpc.Message
	size int64
}

const serializedMailboxBytes = 32 * 1024 * 1024

func newSerializedPersistentReader(base mcp.Connection) *serializedPersistentReader {
	ctx, cancel := context.WithCancel(context.Background())
	r := &serializedPersistentReader{Connection: base, queue: make(chan persistentReaderFrame, 64), done: make(chan struct{}), cancel: cancel}
	go r.run(ctx)
	return r
}

func (r *serializedPersistentReader) run(ctx context.Context) {
	defer close(r.done)
	for {
		msg, err := r.Connection.Read(ctx)
		if err != nil || msg == nil {
			if err == nil {
				err = io.EOF
			}
			r.err = err
			return
		}
		r.mu.Lock()
		if resp, ok := msg.(*jsonrpc.Response); ok {
			if r.loggingID.IsValid() && resp.ID == r.loggingID {
				if r.loggingReply != nil {
					r.loggingEnabled = resp.Error == nil
					select {
					case r.loggingReply <- (resp.Error == nil):
					default:
					}
				}
				r.mu.Unlock()
				continue
			}
			if r.initializeID.IsValid() && resp.ID == r.initializeID {
				var result struct{ Capabilities map[string]json.RawMessage }
				r.loggingCap = resp.Error == nil && json.Unmarshal(resp.Result, &result) == nil && validLoggingCapability(result.Capabilities["logging"])
				r.initializeID = jsonrpc.ID{}
			}
		}
		if n, ok := msg.(*jsonrpc.Request); ok && !n.ID.IsValid() && n.Method == "notifications/message" {
			enabled := r.loggingEnabled
			r.mu.Unlock()
			if enabled {
				r.logExecution(n.Params)
			}
			continue
		}
		// Other idle notifications have no logical recipient.
		// Preserve late responses for the existing retirement/alias filter.
		_, response := msg.(*jsonrpc.Response)
		if !r.active && !response {
			r.idle.Add(1)
			r.mu.Unlock()
			continue
		}
		encoded, encodeErr := jsonrpc.EncodeMessage(msg)
		size := int64(len(encoded))
		if encodeErr != nil || r.queuedBytes.Add(size) > serializedMailboxBytes {
			if encodeErr == nil {
				r.queuedBytes.Add(-size)
			}
			r.mu.Unlock()
			r.err = io.ErrShortBuffer
			_ = r.Close()
			return
		}
		select {
		case r.queue <- persistentReaderFrame{msg: msg, size: size}:
			if resp, ok := msg.(*jsonrpc.Response); ok && r.active && resp.ID == r.expected {
				r.active = false
			}
			r.mu.Unlock()
		default:
			r.queuedBytes.Add(-size)
			r.mu.Unlock()
			r.err = io.ErrShortBuffer
			_ = r.Close()
			return
		}
	}
}

func (r *serializedPersistentReader) Write(ctx context.Context, msg jsonrpc.Message) error {
	select {
	case <-r.done:
		return io.ErrClosedPipe
	default:
	}
	if req, ok := msg.(*jsonrpc.Request); ok && req.ID.IsValid() {
		r.mu.Lock()
		r.active = true
		r.expected = req.ID
		if req.Method == "initialize" {
			r.initializeID = req.ID
			r.loggingCap = false
			r.loggingEnabled = false
		}
		r.mu.Unlock()
	}
	err := r.Connection.Write(ctx, msg)
	if err == nil {
		if req, ok := msg.(*jsonrpc.Request); ok && !req.ID.IsValid() && req.Method == initializedNotificationMethod {
			r.negotiateLogging(ctx)
		}
	}
	return err
}

func (r *serializedPersistentReader) Read(ctx context.Context) (jsonrpc.Message, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	select {
	case frame := <-r.queue:
		r.queuedBytes.Add(-frame.size)
		return frame.msg, nil
	default:
	}
	select {
	case frame := <-r.queue:
		r.queuedBytes.Add(-frame.size)
		return frame.msg, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-r.done:
		select {
		case frame := <-r.queue:
			r.queuedBytes.Add(-frame.size)
			return frame.msg, nil
		default:
			return nil, r.err
		}
	}
}

func (r *serializedPersistentReader) Close() error {
	r.closeOnce.Do(func() { r.cancel(); r.closeErr = r.Connection.Close() })
	return r.closeErr
}

// The serialized lifecycle slot remains held during this optional handshake.
func (r *serializedPersistentReader) negotiateLogging(ctx context.Context) {
	r.mu.Lock()
	if !r.loggingCap || r.loggingAttempted {
		r.mu.Unlock()
		return
	}
	r.loggingAttempted = true
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		r.mu.Unlock()
		return
	}
	id, _ := jsonrpc.MakeID("tunnel-local-logging-" + hex.EncodeToString(nonce[:]))
	reply := make(chan bool, 1)
	r.loggingID = id
	r.loggingReply = reply
	r.mu.Unlock()
	defer func() { r.mu.Lock(); r.loggingReply = nil; r.mu.Unlock() }()
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	if err := r.Connection.Write(ctx, &jsonrpc.Request{ID: id, Method: "logging/setLevel", Params: json.RawMessage(`{"level":"info"}`)}); err != nil {
		return
	}
	select {
	case <-reply:
	case <-ctx.Done():
	case <-r.done:
	}
}
