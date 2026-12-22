package mcpclient

import (
	"context"
	"fmt"
	"go.uber.org/fx"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/openai/tunnel-client/pkg/types"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestMultiplexedRuntimeLifecycle(t *testing.T) {
	for _, mode := range []string{"", "serialized", "multiplexed"} {
		t.Run(mode, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			logFile, err := os.CreateTemp(t.TempDir(), "idle")
			require.NoError(t, err)
			defer logFile.Close()
			lifecycle := &stubLifecycle{}
			factory := newStdioCommandTransportFactory(slog.New(slog.NewTextHandler(logFile, nil)), lifecycle, &stubShutdowner{})
			provider := stdioTransportProvider{commandFactory: factory}
			transport, err := provider.Build(TransportBuildParams{Config: &runtimeconfig.MCPConfig{StdioForwardingMode: mode, MaxConcurrentRequests: 4}, Binding: runtimeconfig.MCPChannelBinding{Channel: types.DefaultChannel, CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}}})
			require.NoError(t, err)
			child := factory.transportForChannel(types.DefaultChannel)
			if mode != "multiplexed" {
				require.NotSame(t, child, transport)
				startStdioCommand(t, lifecycle.hooks[0])
				return
			}
			require.Same(t, child, transport)
			forwarder, err := NewMultiplexedStdioForwardingTransport(transport, 4, true)
			require.NoError(t, err)
			f := forwarder.(*multiplexedStdioFactory)
			require.Len(t, lifecycle.hooks, 2)
			_, err = NewMultiplexedStdioForwardingTransport(transport, 4, true)
			require.Error(t, err)
			require.Len(t, lifecycle.hooks, 2)
			child.SetOnChildLost(func() { panic("foreign callback invoked") })
			_, err = child.Connect(ctx)
			require.ErrorContains(t, err, "owned by multiplexer")
			stopChild := startStdioCommand(t, lifecycle.hooks[0])
			require.NoError(t, lifecycle.hooks[1].OnStart(ctx))
			defer lifecycle.hooks[1].OnStop(context.Background())
			count := func() int {
				b, _ := os.ReadFile(logFile.Name())
				return strings.Count(string(b), "local MCP notification")
			}
			diagnose := func() string {
				f.manager.mu.Lock()
				r, gen := f.manager.router, f.manager.generation
				f.manager.mu.Unlock()
				b, _ := os.ReadFile(logFile.Name())
				detail := "no router"
				if r != nil {
					r.mu.Lock()
					detail = fmt.Sprintf("received=%d dequeued=%d logged=%d queued=%d drops=%d terminal=%v ctx=%v logBusy=%d", r.idleReceived, r.idleDequeued, r.idleLogged, len(r.idle), r.notificationDrops, r.terminal, r.ctx.Err(), len(r.logSlot))
					r.mu.Unlock()
				}
				return fmt.Sprintf("generation=%d child=%+v router=%s logs=%s", gen, child.StdioRuntimeInfo(), detail, b)
			}
			started := time.Now()
			if !assert.Eventually(t, func() bool { return count() >= 1 }, 5*time.Second, 20*time.Millisecond) {
				t.Fatalf("first idle after %s: %s", time.Since(started), diagnose())
			}
			t.Logf("first idle after %s", time.Since(started))
			f.manager.mu.Lock()
			old := f.manager.router
			oldGeneration := f.manager.generation
			f.manager.mu.Unlock()
			require.NotNil(t, old)
			// Invalid owners must not touch the live generation or admission.
			canceled, cancelOwner := context.WithCancel(ctx)
			cancelOwner()
			for _, invalid := range []context.Context{context.Background(), context.TODO(), context.WithoutCancel(ctx), canceled} {
				c, err := f.Connect(invalid)
				require.Nil(t, c)
				if invalid.Err() != nil {
					require.ErrorIs(t, err, invalid.Err())
				} else {
					require.ErrorIs(t, err, ErrNoncancelableOwnerContext)
				}
				f.manager.mu.Lock()
				current, generation := f.manager.router, f.manager.generation
				f.manager.mu.Unlock()
				require.Same(t, old, current)
				require.Equal(t, oldGeneration, generation)
				require.Empty(t, f.manager.handles)
				old.mu.Lock()
				pending := len(old.pending)
				old.mu.Unlock()
				require.Zero(t, pending)
				require.NoError(t, old.ctx.Err())
			}
			// Saturate manager-wide admission before a real child restart.
			require.Empty(t, f.manager.handles)
			var held []ForwardingConnection
			for i := 0; i < cap(f.manager.handles); i++ {
				c, err := f.Connect(ctx)
				require.NoError(t, err)
				held = append(held, c)
				defer c.Close()
			}
			// Hold a completed initialize response without consuming its slot.
			id, err := jsonrpc.MakeID("saturated-preservation")
			require.NoError(t, err)
			_, err = held[0].Write(ctx, nil, &jsonrpc.Request{ID: id, Method: "initialize", Params: []byte("{}")})
			require.NoError(t, err)
			raw := held[0].(*multiplexedForwardingConnection)
			require.Eventually(t, func() bool { return len(raw.pending.result) == 1 }, 5*time.Second, time.Millisecond)
			_, err = f.Connect(ctx)
			require.ErrorContains(t, err, "logical connection limit")
			require.NoError(t, f.ensureRouter(ctx))
			proc, err := os.FindProcess(child.StdioRuntimeInfo().PID)
			require.NoError(t, err)
			require.NoError(t, proc.Kill())
			started = time.Now()
			if !assert.Eventually(t, func() bool { return count() >= 2 }, 10*time.Second, 20*time.Millisecond) {
				t.Fatalf("restart idle after %s: %s", time.Since(started), diagnose())
			}
			t.Logf("restart idle after %s", time.Since(started))
			f.manager.mu.Lock()
			next := f.manager.router
			f.manager.mu.Unlock()
			require.NotNil(t, next)
			require.NotSame(t, old, next)
			// Restart twice more while all original logical slots remain held.
			for restart := 0; restart < 2; restart++ {
				previous := next
				f.manager.mu.Lock()
				previousGeneration := f.manager.generation
				f.manager.mu.Unlock()
				before := count()
				proc, err := os.FindProcess(child.StdioRuntimeInfo().PID)
				require.NoError(t, err)
				require.NoError(t, proc.Kill())
				require.Eventually(t, func() bool { return count() > before }, 10*time.Second, 20*time.Millisecond)
				f.manager.mu.Lock()
				next = f.manager.router
				generation := f.manager.generation
				f.manager.mu.Unlock()
				require.NotNil(t, next)
				require.NotSame(t, previous, next)
				require.Greater(t, generation, previousGeneration)
				f.manager.childLost(previousGeneration)
				require.NoError(t, f.ensureRouter(ctx))
				require.Equal(t, cap(f.manager.handles), len(f.manager.handles))
				require.Len(t, raw.pending.result, 1)
			}
			response, err := held[0].Read(ctx)
			require.NoError(t, err)
			require.Equal(t, id, response.(*jsonrpc.Response).ID)
			require.JSONEq(t, "{}", string(response.(*jsonrpc.Response).Result))

			require.Equal(t, cap(f.manager.handles), len(f.manager.handles))
			var wg sync.WaitGroup
			errs := make(chan error, 16)
			for i := 0; i < 8; i++ {
				wg.Add(2)
				go func() { defer wg.Done(); errs <- f.ensureRouter(ctx) }()
				go func() {
					defer wg.Done()
					c, err := f.Connect(ctx)
					if c != nil {
						_ = c.Close()
					}
					if err == nil || !strings.Contains(err.Error(), "logical connection limit") {
						errs <- fmt.Errorf("unexpected admission: %v", err)
					} else {
						errs <- nil
					}
				}()
			}
			wg.Wait()
			close(errs)
			for err := range errs {
				require.NoError(t, err)
			}
			require.Equal(t, cap(f.manager.handles), len(f.manager.handles))
			for _, c := range held {
				require.NoError(t, c.Close())
			}
			require.Empty(t, f.manager.handles)
			fresh, err := f.Connect(ctx)
			require.NoError(t, err)
			require.NoError(t, fresh.Close())

			f.manager.childLost(oldGeneration)
			f.manager.mu.Lock()
			current := f.manager.router
			f.manager.mu.Unlock()
			require.Same(t, next, current)
			_, err = child.Connect(ctx)
			require.ErrorContains(t, err, "owned by multiplexer")
			// Race shutdown against eager installation and logical admission.
			start := make(chan struct{})
			var ready, finished sync.WaitGroup
			failures := make(chan error, 16)
			for i := 0; i < 8; i++ {
				ready.Add(2)
				finished.Add(2)
				go func() {
					defer finished.Done()
					ready.Done()
					<-start
					err := f.ensureRouter(ctx)
					if err != nil && !strings.Contains(err.Error(), "factory closed") {
						failures <- err
					}
				}()
				go func() {
					defer finished.Done()
					ready.Done()
					<-start
					owner, cancel := context.WithCancel(ctx)
					defer cancel()
					c, err := f.Connect(owner)
					if err == nil {
						if c == nil {
							failures <- fmt.Errorf("nil admitted connection")
						}
					} else if c != nil || (!strings.Contains(err.Error(), "factory closed") && !strings.Contains(err.Error(), "logical connection limit")) {
						failures <- fmt.Errorf("unexpected admission: %v", err)
					}
				}()
			}
			ready.Add(1)
			finished.Add(1)
			go func() { defer finished.Done(); ready.Done(); <-start; f.Close() }()
			ready.Wait()
			close(start)
			finished.Wait()
			close(failures)
			for err := range failures {
				require.NoError(t, err)
			}
			require.Eventually(t, func() bool { return len(f.manager.handles) == 0 }, time.Second, time.Millisecond)
			require.ErrorContains(t, f.ensureRouter(ctx), "factory closed")
			f.manager.mu.Lock()
			closedRouter, closedGeneration := f.manager.router, f.manager.generation
			f.manager.mu.Unlock()
			require.Nil(t, closedRouter)
			require.Equal(t, child.Generation(), closedGeneration)
			require.NoError(t, lifecycle.hooks[1].OnStop(ctx))
			require.NoError(t, stopChild())
			select {
			case <-next.done:
			default:
				t.Fatal("reader not joined")
			}
			select {
			case <-next.consumerDone:
			default:
				t.Fatal("consumer not joined")
			}
			_, err = f.Connect(ctx)
			require.Error(t, err)
		})
	}
}

func TestMultiplexedRejectsExistingOwner(t *testing.T) {
	child := newStdioCommandTransport(slog.Default(), &stubLifecycle{}, &stubShutdowner{})
	child.SetOnChildLost(func() {})
	_, err := newMultiplexedStdioFactory(context.Background(), child, 4)
	require.Error(t, err)
	child.SetOnChildLost(nil)
	child.started = true
	_, err = newMultiplexedStdioFactory(context.Background(), child, 4)
	require.Error(t, err)
}

func TestMultiplexedOwnerContractBeforeInstallation(t *testing.T) {
	child := newStdioCommandTransport(slog.Default(), &stubLifecycle{}, &stubShutdowner{})
	f, err := newMultiplexedStdioFactory(context.Background(), child, 1)
	require.NoError(t, err)
	defer f.Close()
	// A newer generation would otherwise attempt physical connection.
	child.mu.Lock()
	child.generation = 1
	child.mu.Unlock()
	canceled, cancel := context.WithCancel(context.Background())
	cancel()
	for _, ctx := range []context.Context{context.Background(), context.TODO(), context.WithoutCancel(canceled), canceled} {
		c, err := f.Connect(ctx)
		require.Nil(t, c)
		if ctx.Err() != nil {
			require.ErrorIs(t, err, ctx.Err())
		} else {
			require.ErrorIs(t, err, ErrNoncancelableOwnerContext)
		}
		require.Nil(t, f.manager.router)
		require.Nil(t, f.manager.handles)
		require.Zero(t, f.manager.generation)
	}
}

// Gate the installation after the factory lock is acquired, before the
// physical connection. Close must serialize with the entire installation.
type installationGateContext struct {
	context.Context
	entered, release chan struct{}
	once             sync.Once
}

func (c *installationGateContext) Err() error {
	c.once.Do(func() {
		close(c.entered)
		select {
		case <-c.release:
		case <-c.Context.Done():
		}
	})
	return c.Context.Err()
}
func TestMultiplexedInitialInstallationClose(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(slog.Default(), lifecycle, &stubShutdowner{})
	_, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}})
	require.NoError(t, err)
	f, err := newMultiplexedStdioFactory(ctx, child, 2)
	require.NoError(t, err)
	defer f.Close()
	stop := startStdioCommand(t, lifecycle.hooks[0])
	defer stop()
	gate := &installationGateContext{Context: ctx, entered: make(chan struct{}), release: make(chan struct{})}
	installed := make(chan error, 1)
	closed := make(chan struct{})
	closing := make(chan struct{})
	go func() { installed <- f.ensureRouter(gate) }()
	select {
	case <-gate.entered:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	go func() { close(closing); f.Close(); close(closed) }()
	<-closing
	require.False(t, f.mu.TryLock(), "installation must own factory lock")
	select {
	case <-closed:
		t.Fatal("close overtook installation")
	default:
	}
	close(gate.release)
	select {
	case err := <-installed:
		require.NoError(t, err)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case <-closed:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	f.manager.mu.Lock()
	router, generation := f.manager.router, f.manager.generation
	f.manager.mu.Unlock()
	require.Nil(t, router)
	require.Equal(t, child.Generation(), generation)
	require.Empty(t, f.manager.handles)
	require.ErrorContains(t, f.ensureRouter(ctx), "factory closed")
	c, err := f.Connect(ctx)
	require.Nil(t, c)
	require.ErrorContains(t, err, "factory closed")
}

func TestMultiplexedRealFxReaderLifecycle(t *testing.T) {
	for _, fail := range []bool{false, true} {
		t.Run(fmt.Sprintf("rollback_%t", fail), func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			var child *stdioCommandTransport
			var factory *multiplexedStdioFactory
			var reader *multiplexedRouter
			var waited chan struct{}
			app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
				child = newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lc, shutdown)
				raw, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestMessageDrivenBaselineChild$", "--", "message-driven"}})
				if err != nil {
					return err
				}
				f, err := NewMultiplexedStdioForwardingTransport(raw, 4, false)
				if err != nil {
					return err
				}
				factory = f.(*multiplexedStdioFactory)
				lc.Append(fx.Hook{OnStart: func(context.Context) error {
					factory.manager.mu.Lock()
					reader = factory.manager.router
					factory.manager.mu.Unlock()
					child.mu.Lock()
					waited = child.waitDone
					child.mu.Unlock()
					if fail {
						return fmt.Errorf("fixture startup rollback")
					}
					return nil
				}})
				return nil
			}))
			require.NoError(t, app.Err())
			err := app.Start(ctx)
			if fail {
				require.ErrorContains(t, err, "fixture startup rollback")
			} else {
				require.NoError(t, err)
				defer app.Stop(ctx)
				require.NotNil(t, reader)
				_, err = child.Connect(ctx)
				require.ErrorContains(t, err, "owned by multiplexer")
				_, err = NewMultiplexedStdioForwardingTransport(child, 4, false)
				require.Error(t, err)
				require.NoError(t, app.Stop(ctx))
			}
			require.NotNil(t, reader)
			select {
			case <-reader.done:
			default:
				t.Fatal("reader not joined")
			}
			select {
			case <-reader.consumerDone:
			default:
				t.Fatal("consumer not joined")
			}
			select {
			case <-waited:
			default:
				t.Fatal("child wait not completed")
			}
		})
	}
}
func TestMultiplexedRealFxChildStartFailure(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	var child *stdioCommandTransport
	app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
		child = newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lc, shutdown)
		raw, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{filepath.Join(t.TempDir(), "missing-executable")}})
		if err != nil {
			return err
		}
		_, err = NewMultiplexedStdioForwardingTransport(raw, 4, false)
		return err
	}))
	require.NoError(t, app.Err())
	require.ErrorContains(t, app.Start(ctx), "start stdio command")
	require.False(t, child.started)
	require.Nil(t, child.cmd.Process)
	_, err := child.stdin.Write([]byte("test"))
	require.Error(t, err)
	_, err = child.stdout.Read(make([]byte, 1))
	require.Error(t, err)
}

func TestMultiplexedRealFxActiveShutdown(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	w := &lifecycleBlockedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	defer close(w.release)
	var child *stdioCommandTransport
	var factory *multiplexedStdioFactory
	app := fx.New(fx.NopLogger, fx.Invoke(func(lc fx.Lifecycle, shutdown fx.Shutdowner) error {
		child = newStdioCommandTransport(slog.New(slog.NewTextHandler(w, nil)), lc, shutdown)
		raw, e := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{os.Args[0], "-test.run=^TestRealFxShutdownChild$", "--", "shutdown"}})
		if e != nil {
			return e
		}
		f, e := NewMultiplexedStdioForwardingTransport(raw, 2, false)
		if e != nil {
			return e
		}
		factory = f.(*multiplexedStdioFactory)
		return nil
	}))
	require.NoError(t, app.Err())
	require.NoError(t, app.Start(ctx))
	defer app.Stop(ctx)
	lifecycleAwait(t, w.entered)
	factory.manager.mu.Lock()
	r := factory.manager.router
	factory.manager.mu.Unlock()
	child.mu.Lock()
	waited := child.waitDone
	child.mu.Unlock()
	owner, stopOwner := context.WithCancel(ctx)
	defer stopOwner()
	c, e := factory.Connect(owner)
	require.NoError(t, e)
	defer c.Close()
	id, e := jsonrpc.MakeID("pending")
	require.NoError(t, e)
	_, e = c.Write(owner, nil, &jsonrpc.Request{ID: id, Method: "tools/call", Params: []byte(`{"name":"fixture","_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}`)})
	require.NoError(t, e)
	r.mu.Lock()
	n := len(r.pending)
	r.mu.Unlock()
	require.Equal(t, 1, n)
	readDone := make(chan error, 1)
	go func() { _, e := c.Read(owner); readDone <- e }()
	require.NoError(t, app.Stop(ctx))
	for _, ch := range []<-chan struct{}{r.done, r.consumerDone} {
		select {
		case <-ch:
		default:
			t.Fatal("router worker not joined")
		}
	}
	select {
	case <-waited:
	default:
		t.Fatal("child not reaped")
	}
	select {
	case e := <-readDone:
		require.Error(t, e)
	case <-ctx.Done():
		t.Fatal("pending read not released")
	}
	require.NoError(t, c.Close())
	require.Empty(t, factory.manager.handles)
	r.mu.Lock()
	n = len(r.pending)
	r.mu.Unlock()
	require.Zero(t, n)
	require.EqualValues(t, 1, w.calls.Load())
}

func TestRealFxShutdownChild(t *testing.T) {
	if len(os.Args) != 4 || os.Args[3] != "shutdown" {
		return
	}
	fmt.Fprintln(os.Stdout, `{"jsonrpc":"2.0","method":"notifications/fixture"}`)
	_, _ = io.Copy(io.Discard, os.Stdin)
	os.Exit(0)
}
