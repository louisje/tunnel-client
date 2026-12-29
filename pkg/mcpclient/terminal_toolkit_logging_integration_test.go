//go:build terminal_toolkit_integration

package mcpclient

import (
	"context"
	"encoding/json"
	"log/slog"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/stretchr/testify/require"
)

type integrationLogBuffer struct {
	mu    sync.Mutex
	lines []string
}

func (b *integrationLogBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.lines = append(b.lines, string(p))
	return len(p), nil
}
func (b *integrationLogBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return strings.Join(b.lines, "")
}

func TestRealToolkitExecutionLogging(t *testing.T) {
	node, entry := os.Getenv("TERMINAL_TOOLKIT_NODE"), os.Getenv("TERMINAL_TOOLKIT_ENTRY")
	require.True(t, filepath.IsAbs(node))
	require.True(t, filepath.IsAbs(entry))
	home := t.TempDir()
	for _, key := range []string{"HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"} {
		t.Setenv(key, home)
	}
	var logs integrationLogBuffer
	lifecycle := &stubLifecycle{}
	child := newStdioCommandTransport(slog.New(slog.NewJSONHandler(&logs, nil)), lifecycle, &stubShutdowner{})
	base, err := child.Transport(&runtimeconfig.MCPConfig{CommandArgs: []string{node, entry, "--headless"}})
	require.NoError(t, err)
	stop := startStdioCommand(t, lifecycle.hooks[0])
	defer stop()
	tr := NewStdioForwardingTransportWithOptions(NewForwardingTransport(newContextCancellationPreservingSharedConnectionTransport(base)), StdioForwardingOptions{SendInitializedNotification: true})
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	call := func(id, method string, params any) *jsonrpc.Response {
		c, err := tr.Connect(ctx)
		require.NoError(t, err)
		rid, _ := jsonrpc.MakeID(id)
		raw, err := json.Marshal(params)
		require.NoError(t, err)
		_, err = c.Write(ctx, nil, &jsonrpc.Request{ID: rid, Method: method, Params: raw})
		require.NoError(t, err)
		msg, err := c.Read(ctx)
		require.NoError(t, err)
		resp, ok := msg.(*jsonrpc.Response)
		require.True(t, ok, "unexpected upstream frame: %T", msg)
		require.Equal(t, rid, resp.ID)
		require.Nil(t, resp.Error)
		return resp
	}
	init := call("init", "initialize", map[string]any{"protocolVersion": "2025-11-25", "capabilities": map[string]any{}, "clientInfo": map[string]any{"name": "en4", "version": "1"}})
	require.Contains(t, string(init.Result), "logging")
	execute := func(id, code string, timeout int) *jsonrpc.Response {
		return call(id, "tools/call", map[string]any{"name": "execute", "arguments": map[string]any{"runtime": node, "code": code, "timeout": timeout}})
	}
	foreground := execute("fg", "console.log('EN4_PRIVATE_SENTINEL')", 10)
	require.Contains(t, string(foreground.Result), "EN4_PRIVATE_SENTINEL")
	background := execute("bg", "setTimeout(()=>{},1500)", 0)
	match := regexp.MustCompile("executionId: ([a-f0-9-]{36})").FindStringSubmatch(string(background.Result))
	require.Len(t, match, 2, string(background.Result))
	id := match[1]
	require.Eventually(t, func() bool {
		for _, line := range strings.Split(logs.String(), "\n") {
			if strings.Contains(line, id) && strings.Contains(line, `"status":"completed"`) {
				return true
			}
		}
		return false
	}, 15*time.Second, 20*time.Millisecond)
	require.NotContains(t, logs.String(), "EN4_PRIVATE_SENTINEL")
	require.Contains(t, logs.String(), `"status":"running"`)
	call("remove", "tools/call", map[string]any{"name": "removeExecution", "arguments": map[string]any{"executionId": id}})
	cancelled := execute("cancel-bg", "setTimeout(()=>{},30000)", 0)
	cm := regexp.MustCompile("executionId: ([a-f0-9-]{36})").FindStringSubmatch(string(cancelled.Result))
	require.Len(t, cm, 2, string(cancelled.Result))
	call("cancel", "tools/call", map[string]any{"name": "cancelExecution", "arguments": map[string]any{"executionId": cm[1]}})
	require.Eventually(t, func() bool {
		for _, line := range strings.Split(logs.String(), string(rune(10))) {
			if strings.Contains(line, cm[1]) && strings.Contains(line, `"status":"cancelled"`) {
				return true
			}
		}
		return false
	}, 15*time.Second, 20*time.Millisecond)
	call("remove-cancel", "tools/call", map[string]any{"name": "removeExecution", "arguments": map[string]any{"executionId": cm[1]}})
	oldGeneration := child.Generation()
	child.childLost(oldGeneration, "EN4 isolated replacement", nil, "fixture")
	require.Eventually(t, func() bool {
		child.mu.Lock()
		defer child.mu.Unlock()
		return child.active && child.generation > oldGeneration
	}, 15*time.Second, 20*time.Millisecond)
	call("init", "initialize", map[string]any{"protocolVersion": "2025-11-25", "capabilities": map[string]any{}, "clientInfo": map[string]any{"name": "en4", "version": "1"}})
	after := execute("fg", "console.log('EN4_REPLACEMENT')", 10)
	require.Contains(t, string(after.Result), "EN4_REPLACEMENT")
	require.NotContains(t, logs.String(), "EN4_REPLACEMENT")
	t.Log("real Toolkit foreground, idle completion, cancellation, replacement and response isolation passed")
}
