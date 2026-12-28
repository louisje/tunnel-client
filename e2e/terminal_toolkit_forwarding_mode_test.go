//go:build terminal_toolkit_integration

package e2e_test

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/require"

	"github.com/openai/tunnel-client/pkg/config"
	"github.com/openai/tunnel-client/pkg/controlplane/wiretypes"
	harnesspkg "github.com/openai/tunnel-client/testsupport/e2e"
	"github.com/openai/tunnel-client/testsupport/mocktunnelservice"
)

// Explicit opt-in cross-project acceptance. The test starts a headless
// Toolkit from a supplied local build in an isolated home, never the
// installed service or shared default socket.
func TestHarnessStdioToBuiltTerminalToolkitSystemInfo(t *testing.T) {
	node := os.Getenv("TERMINAL_TOOLKIT_NODE")
	entry := os.Getenv("TERMINAL_TOOLKIT_ENTRY")
	for _, path := range []string{node, entry} {
		require.True(t, filepath.IsAbs(path), "supply absolute TERMINAL_TOOLKIT_NODE and TERMINAL_TOOLKIT_ENTRY paths")
		info, err := os.Stat(path)
		require.NoError(t, err)
		require.False(t, info.IsDir())
	}

	for _, mode := range []string{"serialized", "multiplexed"} {
		for _, codemode := range []bool{false, true} {
			name := "standard"
			if codemode {
				name = "codemode"
			}
			t.Run(mode+"/"+name, func(t *testing.T) {
				dir := t.TempDir()
				args := []string{"env", "HOME=" + dir, "USERPROFILE=" + dir,
					"XDG_CONFIG_HOME=" + dir, "APPDATA=" + dir, "LOCALAPPDATA=" + dir,
					node, entry, "--headless"}
				params := map[string]any{"name": "systemInfo", "arguments": map[string]any{}}
				if codemode {
					args = append(args, "--codemode")
					params = map[string]any{"name": "codemode", "arguments": map[string]any{"code": "text(await tools.systemInfo({}))"}}
				}
				payload, err := json.Marshal(map[string]any{
					"jsonrpc": "2.0", "id": "system-info", "method": "tools/call", "params": params,
				})
				require.NoError(t, err)
				command := mocktunnelservice.CommandResponse{
					Command: mocktunnelservice.NewCommand("system-info", payload, nil),
					ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
						RequestID: "system-info",
						Assert: func(tb testing.TB, response mocktunnelservice.ReceivedResponse) {
							require.Equal(tb, http.StatusOK, response.ResponseCode)
							require.Equal(tb, string(wiretypes.ResponsePayloadJSONRPC), response.ResponseType)
							var envelope struct {
								ID     string          `json:"id"`
								Error  json.RawMessage `json:"error"`
								Result struct {
									IsError bool `json:"isError"`
									Content []struct {
										Text string `json:"text"`
									} `json:"content"`
								} `json:"result"`
							}
							require.NoError(tb, json.Unmarshal(response.JSONResponse, &envelope))
							require.Equal(tb, "system-info", envelope.ID)
							require.Empty(tb, envelope.Error)
							require.False(tb, envelope.Result.IsError)
							require.NotEmpty(tb, envelope.Result.Content)
							var info struct {
								MCP struct {
									StdioForwardingMode string `json:"stdioForwardingMode"`
									ModeSource          string `json:"modeSource"`
								} `json:"mcp"`
							}
							require.NoError(tb, json.Unmarshal([]byte(envelope.Result.Content[0].Text), &info))
							require.Equal(tb, mode, info.MCP.StdioForwardingMode)
							require.Equal(tb, "initialize-metadata", info.MCP.ModeSource)
						},
					}},
				}
				h := harnesspkg.NewHarness(t,
					harnesspkg.WithMCPCommand(args),
					harnesspkg.WithClientConfig(func(cfg *config.Config) {
						cfg.MCP.StdioForwardingMode = mode
						cfg.MCP.MaxConcurrentRequests = 1
					}),
					harnesspkg.WithControlPlaneOptions(
						mocktunnelservice.WithInitializationPhaseCommandsWithoutSessionHeaders(),
						mocktunnelservice.WithCommandResponses(command),
					),
				)
				h.ExecuteScenarious(t)
				require.Len(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched), 3)
				require.Empty(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchUnexpected))
			})
		}
	}
}
