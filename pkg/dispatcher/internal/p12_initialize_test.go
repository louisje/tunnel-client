package dispatcherinternal

import (
	"fmt"
	"github.com/openai/tunnel-client/pkg/mcpclient"
	"github.com/stretchr/testify/require"
	"testing"
)

func TestP12InitializeConflictClassification(t *testing.T) {
	require.Equal(t, transportErrorKind("initialize_conflict"), classifyTransportErrorKind(0, fmt.Errorf("wrapped: %w", mcpclient.ErrMultiplexedInitializeConflict)))
}
