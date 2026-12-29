package mcpclient

import (
	"context"
	"io"
	"sync"
	"sync/atomic"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// One reader per shared physical connection. Logical cancellation only stops
// the mailbox wait; physical close stops the reader.
type serializedPersistentReader struct {
	mcp.Connection
	mu          sync.Mutex
	queue       chan persistentReaderFrame
	queuedBytes atomic.Int64
	done        chan struct{}
	cancel      context.CancelFunc
	err         error
	active      bool
	expected    jsonrpc.ID
	idle        atomic.Uint64
	closeOnce   sync.Once
	closeErr    error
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
		// Idle notifications have no logical recipient. EN-3 will add local consumption.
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
		r.mu.Unlock()
	}
	return r.Connection.Write(ctx, msg)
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
