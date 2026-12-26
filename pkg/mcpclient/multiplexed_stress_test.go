package mcpclient

import (
	"context"
	"errors"
	"io"
	"net"
	"os"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/stretchr/testify/require"
)

// Explicit generation barriers, not sleeps or global goroutine counts.
func TestMultiplexedStressBaseline(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	budget := newMultiplexedMemoryBudget(1024)
	m := &multiplexedGenerationManager{budget: budget}
	defer m.Close()
	var before, after runtime.MemStats
	runtime.ReadMemStats(&before)
	n := &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}
	charge := int64(len(n.Method))
	for gen := uint64(1); gen <= 16; gen++ {
		old := m.router
		a, b := mcp.NewInMemoryTransports()
		conn, e := a.Connect(ctx)
		require.NoError(t, e)
		peer, e := b.Connect(ctx)
		require.NoError(t, e)
		require.NoError(t, m.replace(ctx, gen, conn, 4))
		if old != nil {
			select {
			case <-old.done:
			default:
				t.Fatal("retired router not joined")
			}
		}
		used, _, _ := budget.snapshot()
		require.Zero(t, used)
		for i := 0; i < 4; i++ {
			m.router.routeNotification(n)
		}
		used, _, _ = budget.snapshot()
		require.Equal(t, 4*charge, used)
		m.router.routeNotification(n)
		used, _, _ = budget.snapshot()
		require.Equal(t, 4*charge, used)
		t.Cleanup(func() { _ = peer.Close() })
	}
	m.Close()
	used, peak, limit := budget.snapshot()
	require.Zero(t, used)
	require.Equal(t, 4*charge, peak)
	require.EqualValues(t, 1024, limit)
	runtime.ReadMemStats(&after)
	t.Logf("generations=16 retained_peak=%d final=%d total_alloc_delta=%d mallocs_delta=%d (process-wide diagnostic, not heap cap)", peak, used, after.TotalAlloc-before.TotalAlloc, after.Mallocs-before.Mallocs)
}

var stressReadFault = errors.New("injected independent read fault")
var stressWriteFault = errors.New("injected independent write fault")

type stressFaultConnection struct {
	mcp.Connection
	readFault    chan struct{}
	writeEntered chan struct{}
	writeFault   chan struct{}
}

func (c *stressFaultConnection) Read(ctx context.Context) (jsonrpc.Message, error) {
	select {
	case <-c.readFault:
		return nil, stressReadFault
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}
func (c *stressFaultConnection) Write(ctx context.Context, msg jsonrpc.Message) error {
	c.writeEntered <- struct{}{}
	<-c.writeFault
	return stressWriteFault
}

func TestMultiplexedStressIndependentFaults(t *testing.T) {
	for _, stage := range []string{"write-first", "read-first", "replacement", "shutdown"} {
		t.Run(stage, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			budget := newMultiplexedMemoryBudget(1024)
			m := &multiplexedGenerationManager{budget: budget}
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			fault := &stressFaultConnection{Connection: conn, readFault: make(chan struct{}), writeEntered: make(chan struct{}, 1), writeFault: make(chan struct{})}
			var once sync.Once
			release := func() { once.Do(func() { close(fault.writeFault) }) }
			defer m.Close()
			defer release()
			require.NoError(t, m.replace(ctx, 1, fault, 4))
			r := m.router
			id, _ := jsonrpc.MakeID("fault")
			q := &jsonrpc.Request{ID: id, Method: "ping"}
			done := make(chan error, 1)
			go func() { _, e := r.call(ctx, q); done <- e }()
			select {
			case <-fault.writeEntered:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			charge := multiplexedRequestBytes(ctx, q)
			used, _, _ := budget.snapshot()
			require.Equal(t, charge, used)
			switch stage {
			case "write-first":
				release()
				require.ErrorIs(t, <-done, stressWriteFault)
				close(fault.readFault)
				<-r.done
			case "read-first":
				close(fault.readFault)
				<-r.done
				used, _, _ = budget.snapshot()
				require.Equal(t, charge, used)
				release()
				require.ErrorIs(t, <-done, stressWriteFault)
			case "replacement":
				close(fault.readFault)
				<-r.done
				x, y := mcp.NewInMemoryTransports()
				next, e := x.Connect(ctx)
				require.NoError(t, e)
				other, e := y.Connect(ctx)
				require.NoError(t, e)
				defer other.Close()
				require.NoError(t, m.replace(ctx, 2, next, 4))
				used, _, _ = budget.snapshot()
				require.Equal(t, charge, used)
				release()
				require.ErrorIs(t, <-done, stressWriteFault)
			case "shutdown":
				close(fault.readFault)
				<-r.done
				var wg sync.WaitGroup
				wg.Add(2)
				go func() { defer wg.Done(); m.Close() }()
				go func() { defer wg.Done(); release() }()
				wg.Wait()
				require.ErrorIs(t, <-done, stressWriteFault)
			}
			require.True(t, r.retired.Load())
			if stage == "write-first" {
				require.ErrorIs(t, r.terminal, stressWriteFault)
			} else {
				require.ErrorIs(t, r.terminal, stressReadFault)
			}
			m.Close()
			used, _, _ = budget.snapshot()
			require.Zero(t, used)
		})
	}
}

type stressMixedFaultConnection struct {
	mcp.Connection
	reads          chan jsonrpc.Message
	readFault      chan struct{}
	warningEntered chan struct{}
	warningFault   chan struct{}
}

func (c *stressMixedFaultConnection) Read(ctx context.Context) (jsonrpc.Message, error) {
	select {
	case m := <-c.reads:
		return m, nil
	case <-c.readFault:
		return nil, stressReadFault
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}
func (c *stressMixedFaultConnection) Write(ctx context.Context, msg jsonrpc.Message) error {
	if q, ok := msg.(*jsonrpc.Request); ok && q.Method == "notifications/tunnel/response_timeout_warning" {
		close(c.warningEntered)
		<-c.warningFault
		return stressWriteFault
	}
	return c.Connection.Write(ctx, msg)
}
func TestMultiplexedStressMixedFaultOwnership(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	budget := newMultiplexedMemoryBudget(2048)
	m := &multiplexedGenerationManager{budget: budget}
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	f := &stressMixedFaultConnection{Connection: conn, reads: make(chan jsonrpc.Message), readFault: make(chan struct{}), warningEntered: make(chan struct{}), warningFault: make(chan struct{})}
	var once sync.Once
	release := func() { once.Do(func() { close(f.warningFault) }) }
	defer m.Close()
	defer release()
	require.NoError(t, m.replace(ctx, 1, f, 4))
	r := m.router
	makeRequest := func(id string) *jsonrpc.Request {
		key, _ := jsonrpc.MakeID(id)
		return &jsonrpc.Request{ID: key, Method: "ping"}
	}
	begin := func(q *jsonrpc.Request) (*multiplexedPending, jsonrpc.ID) {
		type outcome struct {
			p *multiplexedPending
			e error
		}
		done := make(chan outcome, 1)
		go func() { _, p, e := r.begin(ctx, q); done <- outcome{p, e} }()
		wire, e := peer.Read(ctx)
		require.NoError(t, e)
		o := <-done
		require.NoError(t, o.e)
		return o.p, wire.(*jsonrpc.Request).ID
	}
	buffered, key := begin(makeRequest("buffered"))
	f.reads <- &jsonrpc.Response{ID: key, Result: []byte("{}")}
	// A second read handoff proves the first response was published.
	f.reads <- &jsonrpc.Request{Method: "notifications/terminal-toolkit/test"}
	pending, _ := begin(makeRequest("pending"))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	written := make(chan error, 1)
	go func() { _, e := c.Write(ctx, nil, makeRequest("warning")); written <- e }()
	_, e = peer.Read(ctx)
	require.NoError(t, e)
	require.NoError(t, <-written)
	warning := make(chan error, 1)
	go func() { warning <- c.(*multiplexedForwardingConnection).SendResponseTimeoutWarning(ctx, []byte("{}")) }()
	select {
	case <-f.warningEntered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	usedBefore, _, _ := budget.snapshot()
	require.Positive(t, usedBefore)
	close(f.readFault)
	<-r.done
	require.ErrorIs(t, r.terminal, stressReadFault)
	_, e = r.await(ctx, pending)
	require.ErrorIs(t, e, stressReadFault)
	response, e := r.await(ctx, buffered)
	require.NoError(t, e)
	require.Equal(t, makeRequest("buffered").ID, response.ID)
	release()
	require.ErrorIs(t, <-warning, stressWriteFault)
	require.ErrorIs(t, r.terminal, stressReadFault)
	require.NoError(t, c.Close())
	m.Close()
	used, _, _ := budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedStressOwnerCancellationPrecedence(t *testing.T) {
	for _, cancelFirst := range []bool{true, false} {
		name := "fault-first"
		if cancelFirst {
			name = "cancel-first"
		}
		t.Run(name, func(t *testing.T) {
			ctx, stop := context.WithTimeout(context.Background(), 5*time.Second)
			defer stop()
			owner, cancel := context.WithCancel(ctx)
			defer cancel()
			budget := newMultiplexedMemoryBudget(1024)
			m := &multiplexedGenerationManager{budget: budget}
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			f := &stressFaultConnection{Connection: conn, readFault: make(chan struct{}), writeEntered: make(chan struct{}, 1), writeFault: make(chan struct{})}
			var once sync.Once
			release := func() { once.Do(func() { close(f.writeFault) }) }
			defer m.Close()
			defer release()
			require.NoError(t, m.replace(ctx, 1, f, 4))
			r := m.router
			id, _ := jsonrpc.MakeID("owner-fault")
			done := make(chan error, 1)
			go func() { _, e := r.call(owner, &jsonrpc.Request{ID: id, Method: "ping"}); done <- e }()
			select {
			case <-f.writeEntered:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			if cancelFirst {
				cancel()
				<-r.done
				release()
				require.ErrorIs(t, <-done, context.Canceled)
				require.ErrorIs(t, r.terminal, context.Canceled)
			} else {
				release()
				require.ErrorIs(t, <-done, stressWriteFault)
				<-r.done
				cancel()
				require.ErrorIs(t, r.terminal, stressWriteFault)
			}
			require.True(t, r.retired.Load())
			m.Close()
			used, _, _ := budget.snapshot()
			require.Zero(t, used)
		})
	}
}

// Observe the physical read boundary without inspecting SDK private fields.
type stressObservedPipe struct {
	reader     io.ReadCloser
	entered    chan struct{}
	returned   chan error
	firstBytes int
	readSizes  chan int
}

func (p *stressObservedPipe) Read(b []byte) (int, error) {
	p.entered <- struct{}{}
	var n int
	var e error
	if p.firstBytes > 0 {
		n, e = io.ReadFull(p.reader, b[:min(len(b), p.firstBytes)])
		p.firstBytes -= n
	} else {
		n, e = p.reader.Read(b)
	}
	if p.readSizes != nil {
		p.readSizes <- n
	}
	p.returned <- e
	return n, e
}
func (p *stressObservedPipe) Close() error { return p.reader.Close() }

func newStressObservedPipeTransport(t *testing.T) (io.ReadCloser, io.WriteCloser) {
	t.Helper()
	if runtime.GOOS == "windows" {
		reader, writer := net.Pipe()
		return reader, writer
	}
	reader, writer, err := os.Pipe()
	require.NoError(t, err)
	return reader, writer
}

func TestMultiplexedStressSDKPipeReclamation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(1024)}
	defer m.Close()
	var old *multiplexedRouter
	var previous *stressObservedPipe
	for gen := uint64(1); gen <= 8; gen++ {
		rd, wr := newStressObservedPipeTransport(t)
		defer wr.Close()
		defer rd.Close()
		p := &stressObservedPipe{reader: rd, entered: make(chan struct{}, 8), returned: make(chan error, 8)}
		conn, e := (&mcp.IOTransport{Reader: &multiplexedFrameReader{reader: p, limit: 1024}, Writer: frameDiscardWriter{}}).Connect(ctx)
		require.NoError(t, e)
		require.NoError(t, m.replace(ctx, gen, conn, 4))
		if old != nil {
			select {
			case <-old.done:
			default:
				t.Fatal("old router not joined")
			}
			select {
			case e := <-previous.returned:
				require.Error(t, e)
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
		}
		select {
		case <-p.entered:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
		// Decoder receives a partial frame, then blocks in its next physical read.
		_, e = io.WriteString(wr, `{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test"`)
		require.NoError(t, e)
		select {
		case e := <-p.returned:
			require.NoError(t, e)
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
		select {
		case <-p.entered:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
		old = m.router
		previous = p
	}
	m.Close()
	select {
	case e := <-previous.returned:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	used, _, _ := m.budget.snapshot()
	require.Zero(t, used)
}
func TestMultiplexedStressSDKNotificationBatchTracking(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	n := `{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test"}`
	for _, tc := range []struct{ name, wire, err string }{
		{"within-batch", "[" + n + "," + n + "]\n", "duplicate message ID"},
		{"across-batches", "[" + n + "]\n[" + n + "]\n", "previously seen request"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c, e := (&mcp.IOTransport{Reader: &multiplexedFrameReader{reader: strings.NewReader(tc.wire), limit: 1024}, Writer: frameDiscardWriter{}}).Connect(ctx)
			require.NoError(t, e)
			r := newMultiplexedRouter(ctx, c, 4)
			defer r.Close()
			select {
			case <-r.done:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			require.ErrorContains(t, r.terminal, tc.err)
			require.True(t, r.retired.Load())
			used, _, _ := r.budget.snapshot()
			require.Zero(t, used)
		})
	}
}

func TestMultiplexedStressSDKReadAheadFencing(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	m := &multiplexedGenerationManager{budget: newMultiplexedMemoryBudget(1024)}
	defer m.Close()
	rd, wr := newStressObservedPipeTransport(t)
	defer wr.Close()
	defer rd.Close()
	n := `{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test"}`
	p := &stressObservedPipe{firstBytes: 2 * (len(n) + 1), readSizes: make(chan int, 8), reader: rd, entered: make(chan struct{}, 8), returned: make(chan error, 8)}
	c, e := (&mcp.IOTransport{Reader: &multiplexedFrameReader{reader: p, limit: 1024}, Writer: frameDiscardWriter{}}).Connect(ctx)
	require.NoError(t, e)
	require.NoError(t, m.replace(ctx, 1, c, 4))
	old := m.router
	select {
	case <-p.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	_, e = io.WriteString(wr, n+"\n"+n+"\n")
	require.NoError(t, e)
	for remaining := 2 * (len(n) + 1); remaining > 0; {
		select {
		case e := <-p.returned:
			require.NoError(t, e)
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
		remaining -= <-p.readSizes
		select {
		case <-p.entered:
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
	}
	// All bytes read; next read occurs after SDK handoff of both frames.

	a, b := mcp.NewInMemoryTransports()
	next, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	require.NoError(t, m.replace(ctx, 2, next, 4))
	select {
	case e := <-p.returned:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	require.True(t, old.retired.Load())
	require.EqualValues(t, 2, old.idleReceived)
	require.Zero(t, m.router.idleReceived)
	used, _, _ := m.budget.snapshot()
	require.Zero(t, used)
	staleA, staleB := mcp.NewInMemoryTransports()
	stale, e := staleA.Connect(ctx)
	require.NoError(t, e)
	stalePeer, e := staleB.Connect(ctx)
	require.NoError(t, e)
	defer stalePeer.Close()
	require.ErrorContains(t, m.replace(ctx, 1, stale, 4), "stale")
	require.EqualValues(t, 2, m.generation)
}

func TestMultiplexedStressProgressBoundary(t *testing.T) {
	id, _ := jsonrpc.MakeID("mux-1")
	for _, delta := range []int{-1, 0, 1} {
		p := &multiplexedPending{progressToken: []byte(`"` + strings.Repeat("x", multiplexedNotificationMaxBytes-len(`{"progress":1,"progressToken":""}`)+delta) + `"`), notifications: make(chan *jsonrpc.Request, 1)}
		r := &multiplexedRouter{budget: newMultiplexedMemoryBudget(65536), pending: map[jsonrpc.ID]*multiplexedPending{id: p}}
		r.routeNotification(&jsonrpc.Request{Method: "notifications/progress", Params: []byte(`{"progressToken":"mux-1","progress":1}`)})
		if delta <= 0 {
			require.Len(t, p.notifications, 1)
			got := <-p.notifications
			require.Len(t, got.Params, multiplexedNotificationMaxBytes+delta)
			r.releaseNotificationLocked(got)
		} else {
			require.Empty(t, p.notifications)
		}
		used, _, _ := r.budget.snapshot()
		require.Zero(t, used)
	}
}

type stressObservedWriter struct {
	*os.File
	entered  chan struct{}
	returned chan error
}

func (w *stressObservedWriter) Write(p []byte) (int, error) {
	close(w.entered)
	n, e := w.File.Write(p)
	w.returned <- e
	return n, e
}
func TestMultiplexedStressSDKBlockedWrite(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	rd, childWrite, e := os.Pipe()
	require.NoError(t, e)
	defer childWrite.Close()
	defer rd.Close()
	childRead, wr, e := os.Pipe()
	require.NoError(t, e)
	defer childRead.Close()
	defer wr.Close()
	w := &stressObservedWriter{File: wr, entered: make(chan struct{}), returned: make(chan error, 1)}
	conn, e := (&mcp.IOTransport{Reader: rd, Writer: w}).Connect(ctx)
	require.NoError(t, e)
	r := newMultiplexedRouter(ctx, conn, 4)
	defer r.Close()
	id, _ := jsonrpc.MakeID("blocked")
	done := make(chan error, 1)
	go func() {
		_, e := r.call(ctx, &jsonrpc.Request{ID: id, Method: "ping", Params: []byte(`"` + strings.Repeat("x", 1<<20) + `"`)})
		done <- e
	}()
	select {
	case <-w.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	r.Close()
	select {
	case e := <-w.returned:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case e := <-done:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	used, _, _ := r.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedStressObservationExactOverflow(t *testing.T) {
	// Allocate the large fixture before starting the transport deadline.
	fault := errors.New(strings.Repeat("x", multiplexedResponseLimit))
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	o, g := newObservationFixture(t)
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	m := &multiplexedGenerationManager{observation: o, observationGeneration: g}
	defer m.Close()
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	r := m.router
	type outcome struct {
		p *multiplexedPending
		e error
	}
	done := make(chan outcome, 1)
	go func() { _, p, e := r.begin(ctx, observationRequest(t, "initialize", "")); done <- outcome{p, e} }()
	wire, e := peer.Read(ctx)
	require.NoError(t, e)
	got := <-done
	require.NoError(t, got.e)
	resp := &jsonrpc.Response{ID: wire.(*jsonrpc.Request).ID, Error: fault}
	require.Less(t, multiplexedResponseSizeLowerBound(resp, got.p.original), int64(multiplexedResponseLimit))
	require.NoError(t, peer.Write(ctx, resp))
	delivered, e := r.await(ctx, got.p)
	require.NoError(t, e)
	require.ErrorContains(t, delivered.Error, "mailbox size")
	require.False(t, observationDetails(o).Initialize.OK)
	m.Close()
	used, _, _ := m.budget.snapshot()
	require.Zero(t, used)
}

func TestMultiplexedStressConcurrentAllocation(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	budget := newMultiplexedMemoryBudget(8 << 20)
	m := &multiplexedGenerationManager{budget: budget, requireInit: true}
	defer m.Close()
	a, b := mcp.NewInMemoryTransports()
	conn, e := a.Connect(ctx)
	require.NoError(t, e)
	peer, e := b.Connect(ctx)
	require.NoError(t, e)
	defer peer.Close()
	var before, after runtime.MemStats
	runtime.ReadMemStats(&before)
	peak := before.HeapAlloc
	sample := func() { var s runtime.MemStats; runtime.ReadMemStats(&s); peak = max(peak, s.HeapAlloc) }
	require.NoError(t, m.replace(ctx, 1, conn, 4))
	c, e := m.Connect(ctx)
	require.NoError(t, e)
	defer c.Close()
	id, _ := jsonrpc.MakeID(strings.Repeat("s", 256<<10))
	shim, e := c.Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "tools/call"})
	require.NoError(t, e)
	require.NotNil(t, shim.PreservedError)
	defer shim.PreservedError.Release()
	require.NoError(t, c.Close())
	rd, wr, e := os.Pipe()
	require.NoError(t, e)
	defer wr.Close()
	defer rd.Close()
	p := &stressObservedPipe{reader: rd, entered: make(chan struct{}, 32), returned: make(chan error, 32)}
	sdk, e := (&mcp.IOTransport{Reader: &multiplexedFrameReader{reader: p, limit: 2 << 20}, Writer: frameDiscardWriter{}}).Connect(ctx)
	require.NoError(t, e)
	require.NoError(t, m.replace(ctx, 2, sdk, 4))
	r := m.router
	// Hold a large request reservation and response mailbox while SDK reads a partial frame.
	payload := []byte(`"` + strings.Repeat("x", 256<<10) + `"`)
	request := &jsonrpc.Request{ID: id, Method: "ping", Params: payload}
	lease, ok := budget.tryReserve(multiplexedRequestBytes(ctx, request))
	require.True(t, ok)
	defer lease.release()
	pending := &multiplexedPending{original: id, result: make(chan *jsonrpc.Response, 1)}
	r.mu.Lock()
	delivered := r.enqueueResponseLocked(pending, &jsonrpc.Response{ID: id, Result: payload})
	r.mu.Unlock()
	require.NotNil(t, delivered)
	require.NoError(t, delivered.Error)
	defer r.discardMailbox(pending)
	r.routeNotification(&jsonrpc.Request{Method: "notifications/terminal-toolkit/test", Params: []byte(`"` + strings.Repeat("n", 8192) + `"`)})
	// SDK decoder reads concurrently, retaining an incomplete JSON value.
	written := make(chan error, 1)
	go func() {
		_, e := wr.WriteString(`{"jsonrpc":"2.0","result":"` + strings.Repeat("d", 256<<10))
		written <- e
	}()
	select {
	case e := <-written:
		require.NoError(t, e)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	sample()
	used, retainedPeak, limit := budget.snapshot()
	require.Positive(t, used)
	require.LessOrEqual(t, retainedPeak, limit)
	r.discardMailbox(pending)
	lease.release()
	m.Close()
	shim.PreservedError.Release()
	used, _, _ = budget.snapshot()
	require.Zero(t, used)
	sample()
	runtime.ReadMemStats(&after)
	t.Logf("retained_peak=%d total_alloc_delta=%d sampled_heap_peak=%d heap_baseline=%d final_retained=%d", retainedPeak, after.TotalAlloc-before.TotalAlloc, peak, before.HeapAlloc, used)
}

// Model a decoded child call already owned by Read before cancellation.
type stressDecodedChildConnection struct {
	mcp.Connection
	decoded, deliver, writeEntered, writeFault chan struct{}
	child                                      *jsonrpc.Request
	readOnce                                   sync.Once
}

func (c *stressDecodedChildConnection) Read(ctx context.Context) (jsonrpc.Message, error) {
	first := false
	c.readOnce.Do(func() { first = true })
	if first {
		close(c.decoded)
		<-c.deliver
		return c.child, nil
	}
	<-ctx.Done()
	return nil, ctx.Err()
}
func (c *stressDecodedChildConnection) Write(context.Context, jsonrpc.Message) error {
	close(c.writeEntered)
	<-c.writeFault
	return stressWriteFault
}
func TestMultiplexedStressDecodedChildTerminalPreservation(t *testing.T) {
	for _, writeFirst := range []bool{true, false} {
		name := "child-first"
		if writeFirst {
			name = "write-first"
		}
		t.Run(name, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			a, b := mcp.NewInMemoryTransports()
			conn, e := a.Connect(ctx)
			require.NoError(t, e)
			peer, e := b.Connect(ctx)
			require.NoError(t, e)
			defer peer.Close()
			childID, _ := jsonrpc.MakeID("child")
			f := &stressDecodedChildConnection{Connection: conn, decoded: make(chan struct{}), deliver: make(chan struct{}), writeEntered: make(chan struct{}), writeFault: make(chan struct{}), child: &jsonrpc.Request{ID: childID, Method: "sampling/createMessage"}}
			r := newMultiplexedRouter(ctx, f, 4)
			var readOnce, writeOnce sync.Once
			deliver := func() { readOnce.Do(func() { close(f.deliver) }) }
			fail := func() { writeOnce.Do(func() { close(f.writeFault) }) }
			defer r.Close()
			defer deliver()
			defer fail()
			select {
			case <-f.decoded:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			id, _ := jsonrpc.MakeID("parent")
			done := make(chan error, 1)
			go func() { _, e := r.call(ctx, &jsonrpc.Request{ID: id, Method: "ping"}); done <- e }()
			select {
			case <-f.writeEntered:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			if writeFirst {
				fail()
				select {
				case e := <-done:
					require.ErrorIs(t, e, stressWriteFault)
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
				deliver()
			} else {
				deliver()
				select {
				case <-r.done:
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
				fail()
				select {
				case e := <-done:
					require.ErrorIs(t, e, stressWriteFault)
				case <-ctx.Done():
					t.Fatal(ctx.Err())
				}
			}
			select {
			case <-r.done:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			if writeFirst {
				require.ErrorIs(t, r.terminal, stressWriteFault)
			} else {
				require.ErrorContains(t, r.terminal, "unsupported child request")
			}
			used, _, _ := r.budget.snapshot()
			require.Zero(t, used)
		})
	}
}
