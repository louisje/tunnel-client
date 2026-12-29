package mcpclient

import (
	"context"
	"io"
	"sync/atomic"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
)

type persistentReaderFixture struct {
	mcp.Connection
	input  chan jsonrpc.Message
	reads  chan struct{}
	active atomic.Int32
}

func (f *persistentReaderFixture) Read(ctx context.Context) (jsonrpc.Message, error) {
	if f.active.Add(1) != 1 {
		panic("multiple physical readers")
	}
	defer f.active.Add(-1)
	select {
	case f.reads <- struct{}{}:
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	select {
	case m := <-f.input:
		return m, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}
func (f *persistentReaderFixture) Write(context.Context, jsonrpc.Message) error { return nil }
func (f *persistentReaderFixture) Close() error                                 { return nil }
func newPersistentFixture() *persistentReaderFixture {
	return &persistentReaderFixture{input: make(chan jsonrpc.Message), reads: make(chan struct{}, 128)}
}
func TestPersistentSerializedIdleAndCancellation(t *testing.T) {
	f := newPersistentFixture()
	r := newSerializedPersistentReader(f)
	defer r.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	await := func() {
		select {
		case <-f.reads:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
	}
	await()
	f.input <- &jsonrpc.Request{Method: "notifications/message"}
	await() // proves idle frame was consumed before any logical Read
	id, _ := jsonrpc.MakeID("one")
	require.NoError(t, r.Write(ctx, &jsonrpc.Request{ID: id, Method: "initialize"}))
	canceled, stop := context.WithCancel(ctx)
	stop()
	_, err := r.Read(canceled)
	require.ErrorIs(t, err, context.Canceled)
	f.input <- &jsonrpc.Response{ID: id}
	await()
	msg, err := r.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, id, msg.(*jsonrpc.Response).ID)
	require.NoError(t, r.Close())
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}
func TestPersistentSerializedMailboxOverflow(t *testing.T) {
	f := newPersistentFixture()
	r := newSerializedPersistentReader(f)
	defer r.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	id, _ := jsonrpc.MakeID("one")
	require.NoError(t, r.Write(ctx, &jsonrpc.Request{ID: id, Method: "tools/call"}))
	for i := 0; i < 65; i++ {
		select {
		case f.input <- &jsonrpc.Request{Method: "notifications/progress"}:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
	}
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	for i := 0; i < 64; i++ {
		_, err := r.Read(ctx)
		require.NoError(t, err)
	}
	_, err := r.Read(ctx)
	require.ErrorIs(t, err, io.ErrShortBuffer)
}

func TestPersistentSerializedByteBudget(t *testing.T) {
	f := newPersistentFixture()
	r := newSerializedPersistentReader(f)
	defer r.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	id, _ := jsonrpc.MakeID("large")
	require.NoError(t, r.Write(ctx, &jsonrpc.Request{ID: id, Method: "tools/call"}))
	payload := make([]byte, serializedMailboxBytes+2)
	payload[0] = '"'
	for i := 1; i < len(payload)-1; i++ {
		payload[i] = 'x'
	}
	payload[len(payload)-1] = '"'
	select {
	case f.input <- &jsonrpc.Response{ID: id, Result: payload}:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	_, err := r.Read(ctx)
	require.ErrorIs(t, err, io.ErrShortBuffer)
	require.Zero(t, r.queuedBytes.Load())
}

func TestPersistentSerializedReplacementIsolation(t *testing.T) {
	old := newPersistentFixture()
	a := newSerializedPersistentReader(old)
	defer a.Close()
	next := newPersistentFixture()
	b := newSerializedPersistentReader(next)
	defer b.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	id, _ := jsonrpc.MakeID("same")
	require.NoError(t, a.Write(ctx, &jsonrpc.Request{ID: id, Method: "tools/call"}))
	require.NoError(t, b.Write(ctx, &jsonrpc.Request{ID: id, Method: "tools/call"}))
	old.input <- &jsonrpc.Response{ID: id, Result: []byte("1")}
	next.input <- &jsonrpc.Response{ID: id, Result: []byte("2")}
	require.NoError(t, a.Close())
	msg, err := b.Read(ctx)
	require.NoError(t, err)
	require.Equal(t, "2", string(msg.(*jsonrpc.Response).Result))
}
