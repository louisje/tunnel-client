package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// NewExperimentalMultiplexedTransport creates an isolated single-generation
// transport for integration testing. It is not selected by runtime config.
// Logical Connect requires a cancelable owner context; cancel it or Close.
func NewExperimentalMultiplexedTransport(ctx context.Context, conn mcp.Connection, limit int) (ForwardingTransport, func()) {
	r := newMultiplexedRouter(ctx, conn, limit)
	return &multiplexedForwardingTransport{router: r}, r.Close
}

func (t *multiplexedForwardingTransport) ConnectCancellationNotification(ctx context.Context) (ForwardingConnection, error) {
	return t.Connect(ctx)
}
