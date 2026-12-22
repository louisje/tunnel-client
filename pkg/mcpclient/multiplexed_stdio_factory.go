package mcpclient

import (
	"context"
	"errors"
	"sync"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"go.uber.org/fx"
)

// Experimental factory: exclusive owner of the raw child transport. Do not
// combine with the shared/serialized wrapper on the same child.
var errUnverifiedCancellationIdentity = errors.New("external cancellation requires verified target incarnation")

type multiplexedStdioFactory struct {
	mu      sync.Mutex
	child   *stdioCommandTransport
	manager multiplexedGenerationManager
	life    context.Context
	limit   int
	closed  bool
}

func newMultiplexedStdioFactory(life context.Context, child *stdioCommandTransport, limit int) (*multiplexedStdioFactory, error) {
	f := &multiplexedStdioFactory{child: child, life: life, limit: limit}
	f.manager.requireInit = true
	f.manager.rejectExternalCancellation = true
	child.mu.Lock()
	defer child.mu.Unlock()
	if child.muxOwner != nil || child.onChildLost != nil || child.started {
		return nil, errors.New("raw stdio transport already owned or started")
	}
	child.muxOwner = f
	child.onMuxChildLost = f.manager.childLost
	return f, nil
}

func (f *multiplexedStdioFactory) Connect(ctx context.Context) (ForwardingConnection, error) {
	if err := validateMultiplexedOwner(ctx); err != nil {
		return nil, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.ensureRouterLocked(ctx); err != nil {
		return nil, err
	}
	return f.manager.Connect(ctx)
}

// Eager installation must not consume logical admission capacity.
func (f *multiplexedStdioFactory) ensureRouter(ctx context.Context) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.ensureRouterLocked(ctx)
}

func (f *multiplexedStdioFactory) ensureRouterLocked(ctx context.Context) error {
	if f.closed || f.life.Err() != nil {
		return errors.New("multiplexed stdio factory closed")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	generation := f.child.Generation()
	f.manager.mu.Lock()
	current := f.manager.generation
	f.manager.mu.Unlock()
	if generation > current {
		conn, err := f.child.connectOwned(ctx, f)
		if err != nil {
			return err
		}
		captured, ok := conn.(interface{ physicalGeneration() (uint64, bool) })
		if !ok {
			_ = conn.Close()
			return errors.New("missing physical generation")
		}
		actual, valid := captured.physicalGeneration()
		if !valid || actual != generation {
			_ = conn.Close()
			return errors.New("child generation changed")
		}
		f.child.mu.Lock()
		if f.child.generation != actual || !f.child.active {
			f.child.mu.Unlock()
			_ = conn.Close()
			return errors.New("child lost before observation capture")
		}
		observation, observationGeneration := f.child.observation, f.child.observationGeneration
		f.child.mu.Unlock()
		f.manager.mu.Lock()
		f.manager.observation = observation
		f.manager.observationGeneration = observationGeneration
		f.manager.mu.Unlock()
		if err = f.manager.replace(f.life, actual, conn, f.limit); err != nil {
			return err
		}
		f.manager.mu.Lock()
		router := f.manager.router
		f.manager.mu.Unlock()
		if router != nil {
			router.startLocalConsumer(f.child.logger)
			go func() {
				<-router.done
				f.mu.Lock()
				defer f.mu.Unlock()
				if !f.closed && f.life.Err() == nil {
					f.child.childLost(actual, "multiplexer terminated", nil, "multiplexer terminated")
				}
			}()
		}
		if f.child.Generation() != actual {
			f.manager.childLost(actual)
			return errors.New("child lost during router installation")
		}
	}
	f.manager.mu.Lock()
	defer f.manager.mu.Unlock()
	if f.manager.closed || f.manager.router == nil || f.manager.router.ctx.Err() != nil {
		return errors.New("no active multiplexer generation")
	}
	return nil
}

func (f *multiplexedStdioFactory) ConnectCancellationNotification(ctx context.Context) (ForwardingConnection, error) {
	// No trusted target incarnation is available in the hosted protocol.
	return nil, errUnverifiedCancellationIdentity
}
func (f *multiplexedStdioFactory) Close() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.closed = true
	f.manager.Close()
}

var _ ForwardingTransport = (*multiplexedStdioFactory)(nil)
var _ mcp.Transport = (*stdioCommandTransport)(nil)

// NewMultiplexedStdioForwardingTransport owns a raw stdio child exclusively.
// Logical Connect requires a cancelable owner context. Callers must cancel
// the owner or Close the connection; eager physical installation is exempt.
func NewMultiplexedStdioForwardingTransport(transport mcp.Transport, limit int, shim bool) (ForwardingTransport, error) {
	child, ok := transport.(*stdioCommandTransport)
	if !ok || child.lifecycle == nil {
		return nil, errors.New("multiplexed mode requires raw stdio transport with lifecycle")
	}
	life, cancel := context.WithCancel(context.Background())
	f, err := newMultiplexedStdioFactory(life, child, limit)
	if err != nil {
		cancel()
		return nil, err
	}
	f.manager.shimInitialized = shim
	child.mu.Lock()
	child.onChildStarted = func(generation uint64, pid int) {
		if life.Err() != nil {
			return
		}
		if err := f.ensureRouter(life); err != nil {
			child.logWarn(context.Background(), "multiplexed stdio reader installation failed")
		}
	}
	child.mu.Unlock()
	child.lifecycle.Append(fx.Hook{OnStart: func(ctx context.Context) error {
		err := f.ensureRouter(ctx)
		if err != nil {
			cancel()
			f.Close()
		}
		return err
	}, OnStop: func(context.Context) error { cancel(); f.Close(); return nil }})
	return f, nil
}

// JSONRPCResponseLimit bounds encoded terminal replies for this experimental transport.
func (f *multiplexedStdioFactory) JSONRPCResponseLimit() int { return multiplexedResponseLimit }
