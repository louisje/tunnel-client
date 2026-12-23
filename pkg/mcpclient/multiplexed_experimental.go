package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// NewExperimentalMultiplexedTransport creates an isolated single-generation
// transport for integration testing. It is not selected by runtime config.
// Logical Connect requires a cancelable owner context; cancel it or Close.
type ExperimentalMultiplexedOptions struct {
	// Optional local-only receiver; generation must be captured by the transport owner.
	ExecutionReceiver     *ExecutionReceiver
	ExecutionGeneration   uint64
	RequireInitialization bool
}

func NewExperimentalMultiplexedTransport(ctx context.Context, conn mcp.Connection, limit int, options ...ExperimentalMultiplexedOptions) (ForwardingTransport, func()) {
	r := newConfiguredMultiplexedRouter(ctx, conn, limit, func(r *multiplexedRouter) {
		for _, opt := range options {
			r.requireInit = opt.RequireInitialization
			r.executionReceiver = opt.ExecutionReceiver
			r.executionGeneration = opt.ExecutionGeneration
		}
	})
	return &multiplexedForwardingTransport{router: r}, r.Close
}

func (t *multiplexedForwardingTransport) ConnectCancellationNotification(ctx context.Context) (ForwardingConnection, error) {
	return t.Connect(ctx)
}
