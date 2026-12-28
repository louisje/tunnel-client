package e2e_test

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/require"

	"github.com/openai/tunnel-client/pkg/config"
	"github.com/openai/tunnel-client/pkg/controlplane/wiretypes"
	"github.com/openai/tunnel-client/pkg/healthstate"
	harnesspkg "github.com/openai/tunnel-client/testsupport/e2e"
	"github.com/openai/tunnel-client/testsupport/mockmcpserver"
	"github.com/openai/tunnel-client/testsupport/mocktunnelservice"
)

func TestHarnessExecuteScenarioWithStdioCommand(t *testing.T) {
	t.Parallel()

	commandArgs := mockmcpserver.StdioServerCommand(t)
	runSimpleToolScenarioWithCommand(t, commandArgs)
}

func TestHarnessStdioLegacyDiscoveryFallbackAcrossReconnects(t *testing.T) {
	t.Parallel()

	for _, code := range []int{-32601, -32602} {
		t.Run(fmt.Sprintf("error_%d", code), func(t *testing.T) {
			t.Parallel()

			var commands []mocktunnelservice.CommandResponse
			var wantMessages []json.RawMessage
			addCommand := func(method string, rpcID any, params any, wantMessage string) {
				request := map[string]any{"jsonrpc": "2.0", "method": method, "params": params}
				if rpcID != nil {
					request["id"] = rpcID
				}
				payload, err := json.Marshal(request)
				require.NoError(t, err)
				wantPayload := payload
				if method == "initialize" {
					var expected map[string]any
					require.NoError(t, json.Unmarshal(payload, &expected))
					expected["params"].(map[string]any)["_meta"] = map[string]any{"terminal-toolkit/stdioForwardingMode": "serialized"}
					wantPayload, err = json.Marshal(expected)
					require.NoError(t, err)
				}
				wantMessages = append(wantMessages, wantPayload)
				requestID := fmt.Sprintf("legacy-discovery-%d", len(commands))
				commands = append(commands, mocktunnelservice.CommandResponse{
					Command: mocktunnelservice.NewCommand(requestID, payload, nil),
					ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
						RequestID: requestID,
						Assert: func(tb testing.TB, response mocktunnelservice.ReceivedResponse) {
							require.Equal(tb, http.StatusOK, response.ResponseCode, "%s: %s", method, response.JSONResponse)
							if rpcID == nil {
								require.Equal(tb, string(wiretypes.ResponsePayloadNotifyAck), response.ResponseType)
								return
							}
							require.Equal(tb, string(wiretypes.ResponsePayloadJSONRPC), response.ResponseType)
							if method == "server/discover" {
								want, err := json.Marshal(map[string]any{
									"jsonrpc": "2.0", "id": rpcID,
									"error": map[string]any{"code": code, "message": "legacy discovery unsupported", "data": map[string]any{"transport": "stdio"}},
								})
								require.NoError(tb, err)
								require.JSONEq(tb, string(want), string(response.JSONResponse))
								return
							}
							var envelope struct {
								ID     json.RawMessage `json:"id"`
								Error  json.RawMessage `json:"error"`
								Result struct {
									ProtocolVersion string `json:"protocolVersion"`
									Tools           []struct {
										Name string `json:"name"`
									} `json:"tools"`
									StructuredContent struct {
										Message string `json:"message"`
									} `json:"structuredContent"`
								} `json:"result"`
							}
							require.NoError(tb, json.Unmarshal(response.JSONResponse, &envelope))
							wantID, err := json.Marshal(rpcID)
							require.NoError(tb, err)
							require.JSONEq(tb, string(wantID), string(envelope.ID))
							require.Empty(tb, envelope.Error)
							switch method {
							case "initialize":
								require.NotEmpty(tb, envelope.Result.ProtocolVersion)
							case "tools/list":
								require.Len(tb, envelope.Result.Tools, 1)
								require.Equal(tb, "hello", envelope.Result.Tools[0].Name)
							case "tools/call":
								require.Equal(tb, wantMessage, envelope.Result.StructuredContent.Message)
							}
						},
					}},
				})
			}
			// The caller owns fallback and may initialize twice before using a
			// shared stdio child. Reconnects reuse RPC IDs, but never queue IDs.
			for cycle := range 3 {
				addCommand("server/discover", "openai-mcp-discover", map[string]any{"_meta": map[string]any{
					"io.modelcontextprotocol/protocolVersion":    "2026-07-28",
					"io.modelcontextprotocol/clientCapabilities": map[string]any{},
				}}, "")
				for _, id := range []int{1, 0} {
					addCommand("initialize", id, map[string]any{
						"protocolVersion": "2025-11-25", "capabilities": map[string]any{},
						"clientInfo": map[string]any{"name": "legacy-discovery-test", "version": "1"},
					}, "")
				}
				addCommand("notifications/initialized", nil, map[string]any{}, "")
				addCommand("tools/list", 2, map[string]any{}, "")
				name := fmt.Sprintf("cycle-%d", cycle)
				addCommand("tools/call", 3, map[string]any{"name": "hello", "arguments": map[string]any{"name": name}}, "hello "+name)
			}

			messageLog, pidLog := t.TempDir()+"/messages.jsonl", t.TempDir()+"/pids.log"
			commandArgs := append([]string{"env",
				fmt.Sprintf("MOCK_MCP_DISCOVER_ERROR_CODE=%d", code),
				"MOCK_MCP_REQUIRE_INITIALIZED=1", "MOCK_MCP_RAW_MESSAGE_LOG=" + messageLog, "MOCK_MCP_PID_LOG=" + pidLog,
			}, mockmcpserver.StdioServerCommand(t)...)
			h := harnesspkg.NewHarness(t,
				harnesspkg.WithMCPCommand(commandArgs),
				harnesspkg.WithControlPlaneOptions(mocktunnelservice.WithCommandResponses(commands...)),
			)
			h.ExecuteScenarious(t)
			require.Len(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched), len(commands))
			require.Empty(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchUnexpected))
			messages, err := os.ReadFile(messageLog)
			require.NoError(t, err)
			lines := strings.Split(strings.TrimSpace(string(messages)), "\n")
			require.Len(t, lines, len(wantMessages), "no synthesized or replayed MCP requests")
			for i, want := range wantMessages {
				require.JSONEq(t, string(want), lines[i])
			}
			pids, err := os.ReadFile(pidLog)
			require.NoError(t, err)
			require.Len(t, strings.Fields(string(pids)), 1, "fallback and reconnects must retain the same child")
		})
	}
}

func TestHarnessStdioOptInInitializesBeforeToolCallWhenControlPlaneOmitsNotification(t *testing.T) {
	t.Parallel()

	runStdioInitializeThenToolScenario(t, true, "MOCK_MCP_REQUIRE_INITIALIZED=1", "initialize\nnotifications/initialized\ntools/call\n")
}

func TestHarnessStdioDefaultDoesNotInjectInitializedNotification(t *testing.T) {
	t.Parallel()

	runStdioInitializationGuardScenario(t, false, false, []mocktunnelservice.CommandResponse{
		stdioGuardInitializeCommand(t),
		stdioGuardToolCommand(t, "before-initialized", false, http.StatusConflict),
	}, "initialize\n")
}

func TestHarnessStdioInitializationGuardRequiresServiceHandshakeAfterRestart(t *testing.T) {
	t.Parallel()

	// Each harness stops its client and child before returning. Reusing the
	// default tunnel ID proves the replacement runtime starts uninitialized.
	for _, generation := range []string{"first_child", "replacement_child"} {
		t.Run(generation, func(t *testing.T) {
			runStdioInitializationGuardScenario(t, false, true, []mocktunnelservice.CommandResponse{
				stdioGuardToolCommand(t, "before-initialize", false, http.StatusConflict),
				stdioGuardInitializeCommand(t),
				stdioGuardToolCommand(t, "before-initialized", false, http.StatusConflict),
				stdioGuardInitializedCommand(t),
				stdioGuardToolCommand(t, "after-initialized", false, http.StatusOK),
			}, "initialize\nnotifications/initialized\ntools/call\n")
		})
	}
}

func TestHarnessStdioInitializationGuardSupportsInitializedNotificationShim(t *testing.T) {
	t.Parallel()

	runStdioInitializationGuardScenario(t, true, true, []mocktunnelservice.CommandResponse{
		stdioGuardToolCommand(t, "before-initialize", false, http.StatusConflict),
		stdioGuardInitializeCommand(t),
		stdioGuardToolCommand(t, "after-initialize", false, http.StatusOK),
	}, "initialize\nnotifications/initialized\ntools/call\n")
}

func TestHarnessStdioSharedChildReinitialize(t *testing.T) {
	t.Parallel()

	const handshake = "initialize\nnotifications/initialized\n"
	for _, tc := range []struct {
		name       string
		shim       bool
		wantStatus int
		wantWrites string
	}{
		{"caller_notification", false, http.StatusConflict, handshake + "tools/call\n" + handshake + "tools/call\n"},
		{"shim_notification", true, http.StatusOK, handshake + "tools/call\n" + handshake + "tools/call\ntools/call\n"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			// Interleave A's call between B's initialize response and notification.
			// With the shim only the injected notification should reach the child.
			runStdioInitializationGuardScenario(t, tc.shim, true, []mocktunnelservice.CommandResponse{
				stdioGuardInitializeCommand(t),
				stdioGuardInitializedCommand(t),
				stdioGuardToolCommand(t, "a-ready", false, http.StatusOK),
				stdioGuardInitializeCommand(t),
				stdioGuardToolCommand(t, "a-during-b-handshake", false, tc.wantStatus),
				stdioGuardInitializedCommand(t),
				stdioGuardToolCommand(t, "a-after-b-handshake", false, http.StatusOK),
			}, tc.wantWrites)
		})
	}
}

func TestHarnessStdioInitializationGuardForwardsSelfContainedRequests(t *testing.T) {
	t.Parallel()

	runStdioInitializationGuardScenario(t, false, false, []mocktunnelservice.CommandResponse{
		stdioGuardToolCommand(t, "self-contained", true, http.StatusOK),
		// A self-contained request does not initialize the legacy session.
		stdioGuardToolCommand(t, "legacy-after-self-contained", false, http.StatusConflict),
	}, "tools/call\n")
}

func TestHarnessStdioInitializationGuardClassifiesRequestsIndependentlyOfChild(t *testing.T) {
	t.Parallel()

	// This child accepts tools without initialization. Metadata-free requests
	// still require the legacy handshake because they carry no stateless signal.
	runStdioInitializationGuardScenario(t, false, false, []mocktunnelservice.CommandResponse{
		stdioGuardToolCommand(t, "legacy-without-initialize", false, http.StatusConflict),
		stdioGuardToolCommand(t, "self-contained", true, http.StatusOK),
	}, "tools/call\n")
}

func runStdioInitializationGuardScenario(t *testing.T, sendInitializedNotification, childRequiresInitialization bool, commands []mocktunnelservice.CommandResponse, wantMessages string, modes ...string) {
	t.Helper()

	logDir := t.TempDir()
	messageLog := filepath.Join(logDir, "stdio-messages.log")
	rawLog := filepath.Join(logDir, "raw.jsonl")
	pidLog := filepath.Join(logDir, "pid")
	commandArgs := []string{"env", "MOCK_MCP_MESSAGE_LOG=" + messageLog, "MOCK_MCP_RAW_MESSAGE_LOG=" + rawLog, "MOCK_MCP_PID_LOG=" + pidLog}
	t.Cleanup(func() {
		if !t.Failed() {
			return
		}
		for _, path := range []string{pidLog, messageLog, rawLog} {
			data, err := os.ReadFile(path)
			if err != nil {
				t.Logf("synthetic fixture %s: %v", filepath.Base(path), err)
				continue
			}
			if len(data) > 8192 {
				data = data[:8192]
			}
			t.Logf("synthetic fixture %s: %q", filepath.Base(path), data)
		}
	})
	if childRequiresInitialization {
		commandArgs = append(commandArgs, "MOCK_MCP_REQUIRE_INITIALIZED=1")
	}
	commandArgs = append(commandArgs, mockmcpserver.StdioServerCommand(t)...)
	opts := []mocktunnelservice.Option{}
	if len(modes) > 0 && modes[0] == "multiplexed" {
		for i := range commands {
			var raw map[string]json.RawMessage
			require.NoError(t, json.Unmarshal(commands[i].Command, &raw))
			raw["shard_token"], _ = json.Marshal(fmt.Sprintf("guard-shard-%d", i))
			var err error
			commands[i].Command, err = json.Marshal(raw)
			require.NoError(t, err)
		}
		opts = append(opts, mocktunnelservice.WithStrictShardMatching())
	}
	opts = append(opts, mocktunnelservice.WithCommandResponses(commands...))
	h := harnesspkg.NewHarness(t,
		harnesspkg.WithMCPCommand(commandArgs),
		harnesspkg.WithScenarioTimeout(3*time.Second),
		harnesspkg.WithClientConfig(func(cfg *config.Config) {
			cfg.MCP.StdioSendInitializedNotification = sendInitializedNotification
			if len(modes) != 0 {
				cfg.MCP.StdioForwardingMode = modes[0]
				cfg.MCP.MaxConcurrentRequests = 1
			}
		}),
		harnesspkg.WithControlPlaneOptions(opts...),
	)
	h.ExecuteScenarious(t)

	messages, err := os.ReadFile(messageLog)
	if err != nil {
		t.Fatalf("read stdio message log: %v", err)
	}
	if got := string(messages); got != wantMessages {
		t.Fatalf("messages delivered to child = %q, want %q", got, wantMessages)
	}
	if got := len(h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched)); got != len(commands) {
		t.Fatalf("posted responses = %d, want %d", got, len(commands))
	}
}

func stdioGuardInitializeCommand(t *testing.T) mocktunnelservice.CommandResponse {
	t.Helper()
	return stdioGuardCommand(t, "initialize", "initialize-1", json.RawMessage(`{
		"jsonrpc":"2.0","id":"initialize-1","method":"initialize",
		"params":{"protocolVersion":"2025-11-25","capabilities":{},
		"clientInfo":{"name":"stdio-guard-e2e","version":"1"}}
	}`), http.StatusOK)
}

func stdioGuardInitializedCommand(t *testing.T) mocktunnelservice.CommandResponse {
	t.Helper()
	return stdioGuardCommand(t, "initialized", "", json.RawMessage(`{
		"jsonrpc":"2.0","method":"notifications/initialized"
	}`), http.StatusOK)
}

func stdioGuardToolCommand(t *testing.T, requestID string, selfContained bool, wantStatus int) mocktunnelservice.CommandResponse {
	t.Helper()
	meta := ""
	if selfContained {
		meta = `,"_meta":{
			"io.modelcontextprotocol/protocolVersion":"2026-07-28",
			"io.modelcontextprotocol/clientCapabilities":{},
			"io.modelcontextprotocol/clientInfo":{"name":"stdio-guard-e2e","version":"1"}
		}`
	}
	// Reuse the JSON-RPC ID across rejected and successful calls to verify a
	// rejected request does not retire an ID that was never sent to the child.
	return stdioGuardCommand(t, requestID, "tool-1", json.RawMessage(`{
		"jsonrpc":"2.0","id":"tool-1","method":"tools/call",
		"params":{"name":"echo","arguments":{"name":"Ada"}`+meta+`}
	}`), wantStatus)
}

func stdioGuardCommand(t *testing.T, requestID, rpcID string, payload json.RawMessage, wantStatus int) mocktunnelservice.CommandResponse {
	t.Helper()
	return mocktunnelservice.CommandResponse{
		// The scenario's shorter failure deadline proves rejection is posted
		// before the normal command response timeout could expire.
		Command: withResponseTimeout(t, mocktunnelservice.NewCommand(requestID, payload, nil), "30s"),
		ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
			RequestID: requestID,
			Assert: func(tb testing.TB, response mocktunnelservice.ReceivedResponse) {
				tb.Helper()
				if response.ResponseCode != wantStatus {
					tb.Fatalf("%s status = %d, want %d; payload=%s", requestID, response.ResponseCode, wantStatus, response.JSONResponse)
				}
				if rpcID == "" {
					if response.ResponseType != string(wiretypes.ResponsePayloadNotifyAck) || len(response.JSONResponse) != 0 {
						tb.Fatalf("notification response = %+v, want empty notify_ack", response)
					}
					return
				}
				if response.ResponseType != string(wiretypes.ResponsePayloadJSONRPC) {
					tb.Fatalf("%s response type = %q, want JSON-RPC", requestID, response.ResponseType)
				}
				var envelope struct {
					JSONRPC string          `json:"jsonrpc"`
					ID      string          `json:"id"`
					Result  json.RawMessage `json:"result"`
					Error   *struct {
						Code    int    `json:"code"`
						Message string `json:"message"`
						Data    struct {
							Origin    string `json:"origin"`
							ErrorType string `json:"error_type"`
						} `json:"data"`
					} `json:"error"`
				}
				if err := json.Unmarshal(response.JSONResponse, &envelope); err != nil {
					tb.Fatalf("decode %s response: %v", requestID, err)
				}
				if envelope.JSONRPC != "2.0" || envelope.ID != rpcID {
					tb.Fatalf("%s response envelope = version %q id %q, want 2.0 id %q", requestID, envelope.JSONRPC, envelope.ID, rpcID)
				}
				if wantStatus == http.StatusConflict {
					const wantMessage = "MCP server is not initialized; send initialize and notifications/initialized before operational requests"
					if envelope.Error == nil || envelope.Error.Code != -32002 || envelope.Error.Message != wantMessage || len(envelope.Result) != 0 {
						tb.Fatalf("%s initialization-required response = %s", requestID, response.JSONResponse)
					}
					if envelope.Error.Data.Origin != "tunnel-client" || envelope.Error.Data.ErrorType != "mcp_initialization_required" {
						tb.Fatalf("%s initialization-required error source = %+v", requestID, envelope.Error.Data)
					}
					return
				}
				if envelope.Error != nil || len(envelope.Result) == 0 {
					tb.Fatalf("%s success response = %s", requestID, response.JSONResponse)
				}
				if rpcID == "tool-1" && !bytes.Contains(envelope.Result, []byte(`"message":"hello Ada"`)) {
					tb.Fatalf("%s tool result = %s", requestID, envelope.Result)
				}
			},
		}},
	}
}

func runStdioInitializeThenToolScenario(t *testing.T, sendInitializedNotification bool, serverEnv, wantMessages string) {
	t.Helper()

	const (
		initializeRequestID = "cmd-initialize"
		initializeCallID    = "initialize-1"
		toolRequestID       = "cmd-tool"
		toolCallID          = "tool-1"
	)

	messageLog := t.TempDir() + "/stdio-messages.log"
	commandArgs := append([]string{
		"env",
		serverEnv,
		"MOCK_MCP_MESSAGE_LOG=" + messageLog,
	}, mockmcpserver.StdioServerCommand(t)...)

	initializeCommand := mocktunnelservice.CommandResponse{
		Command: mocktunnelservice.NewCommand(
			initializeRequestID,
			json.RawMessage(`{
				"jsonrpc":"2.0",
				"id":"`+initializeCallID+`",
				"method":"initialize",
				"params":{
					"protocolVersion":"2025-11-25",
					"capabilities":{},
					"clientInfo":{"name":"openai-mcp (Codex)","version":"1.0.0"}
				}
			}`),
			nil,
		),
		ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
			RequestID: initializeRequestID,
			Assert: func(tb testing.TB, resp mocktunnelservice.ReceivedResponse) {
				if resp.ResponseType != string(wiretypes.ResponsePayloadJSONRPC) {
					tb.Fatalf("initialize response type mismatch: got %q", resp.ResponseType)
				}
				if resp.ResponseCode != http.StatusOK {
					tb.Fatalf("initialize response code mismatch: got %d", resp.ResponseCode)
				}
			},
		}},
	}
	toolCommand := mocktunnelservice.CommandResponse{
		Command: mocktunnelservice.NewCommand(
			toolRequestID,
			json.RawMessage(`{
				"jsonrpc":"2.0",
				"id":"`+toolCallID+`",
				"method":"tools/call",
				"params":{"name":"echo","arguments":{"name":"Ada"}}
			}`),
			nil,
		),
		ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
			RequestID: toolRequestID,
			Assert: func(tb testing.TB, resp mocktunnelservice.ReceivedResponse) {
				if resp.ResponseType != string(wiretypes.ResponsePayloadJSONRPC) {
					tb.Fatalf("tool response type mismatch: got %q", resp.ResponseType)
				}
				if resp.ResponseCode != http.StatusOK {
					tb.Fatalf("tool response code mismatch: got %d", resp.ResponseCode)
				}
			},
		}},
	}

	options := []harnesspkg.HarnessOption{
		harnesspkg.WithMCPCommand(commandArgs),
		harnesspkg.WithScenarioTimeout(3 * time.Second),
		harnesspkg.WithControlPlaneOptions(
			mocktunnelservice.WithCommandResponses(initializeCommand, toolCommand),
		),
	}
	if sendInitializedNotification {
		options = append(options, harnesspkg.WithClientConfig(func(cfg *config.Config) {
			cfg.MCP.StdioSendInitializedNotification = true
		}))
	}
	h := harnesspkg.NewHarness(t, options...)
	h.ExecuteScenarious(t)

	messages, err := os.ReadFile(messageLog)
	if err != nil {
		t.Fatalf("read stdio message log: %v", err)
	}
	if got := string(messages); got != wantMessages {
		t.Fatalf("unexpected stdio lifecycle sequence: got %q want %q", got, wantMessages)
	}
}

func TestHarnessStdioResponseDeadlineKeepsServingAfterTimedOutRequest(t *testing.T) {
	t.Parallel()

	const (
		timedOutRequestID = "cmd-timeout"
		recoveryRequestID = "cmd-recovery"
		timedOutCallID    = "call-timeout"
		recoveryCallID    = timedOutCallID
	)

	invocationLog := t.TempDir() + "/stdio-invocations.log"

	timedOutCommand := mocktunnelservice.CommandResponse{
		Command: withResponseTimeout(t, mocktunnelservice.NewCommand(
			timedOutRequestID,
			json.RawMessage(`{
				"jsonrpc":"2.0",
				"id":"`+timedOutCallID+`",
				"method":"tools/call",
				"params":{
					"name":"echo",
					"arguments":{"name":"timeout","request_id":"timeout"}
				}
			}`),
			nil,
		), "2s"),
		NoResponseExpected: true,
	}
	recoveryCommand := mocktunnelservice.CommandResponse{
		Command: mocktunnelservice.NewCommand(
			recoveryRequestID,
			json.RawMessage(`{
				"jsonrpc":"2.0",
				"id":"`+recoveryCallID+`",
				"method":"tools/call",
				"params":{
					"name":"echo",
					"arguments":{"name":"recovered","request_id":"recovered"}
				}
			}`),
			nil,
		),
		ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
			RequestID: recoveryRequestID,
			Assert: func(tb testing.TB, resp mocktunnelservice.ReceivedResponse) {
				if resp.ResponseType != string(wiretypes.ResponsePayloadJSONRPC) {
					tb.Fatalf("recovery response type mismatch: got %q", resp.ResponseType)
				}
				if resp.ResponseCode != http.StatusOK {
					tb.Fatalf("recovery response code mismatch: got %d", resp.ResponseCode)
				}
				if !bytes.Contains(resp.JSONResponse, []byte(`"message":"hello recovered"`)) {
					tb.Fatalf("recovery response payload mismatch: %s", string(resp.JSONResponse))
				}
				var payload map[string]any
				if err := json.Unmarshal(resp.JSONResponse, &payload); err != nil {
					tb.Fatalf("decode recovery response payload: %v", err)
				}
				if payload["id"] != recoveryCallID {
					tb.Fatalf("recovery response ID mismatch: got %v want %q", payload["id"], recoveryCallID)
				}
			},
		}},
	}

	var logs harnesspkg.LockedBuffer
	commandArgs := append([]string{
		"env",
		"MOCK_MCP_DROP_RESPONSE_NAME=timeout",
		"MOCK_MCP_SERVER_REQUEST_BEFORE_RESPONSE_NAME=recovered",
		"MOCK_MCP_INVOCATION_LOG=" + invocationLog,
	}, mockmcpserver.StdioServerCommand(t)...)
	h := harnesspkg.NewHarness(t,
		harnesspkg.WithMCPCommand(commandArgs),
		harnesspkg.WithLogWriter(&logs),
		harnesspkg.WithScenarioTimeout(8*time.Second),
		harnesspkg.WithClientConfig(func(cfg *config.Config) {
			cfg.Logging.Level = slog.LevelInfo
			// Keep one dispatcher worker so the recovery command can only
			// write after the timed-out lifecycle releases its stdio slot.
			cfg.MCP.MaxConcurrentRequests = 1
		}),
		harnesspkg.WithControlPlaneOptions(
			mocktunnelservice.WithInitializationPhaseCommandsWithoutSessionHeaders(),
			mocktunnelservice.WithCommandResponses(timedOutCommand, recoveryCommand),
		),
	)
	h.ExecuteScenarious(t)

	invocations, err := os.ReadFile(invocationLog)
	if err != nil {
		t.Fatalf("read stdio invocation log: %v", err)
	}
	if got := string(invocations); !strings.Contains(got, "timeout\n") || !strings.Contains(got, "recovered\n") {
		t.Fatalf("stdio server did not observe both commands: %q", got)
	}
	if !strings.Contains(logs.String(), "command response deadline reached; dropping without posting a response") {
		t.Fatalf("missing response deadline log:\n%s", logs.String())
	}
	// ExecuteScenarious stops the client before returning, and normal stdio
	// teardown emits the generic shutdown warning.
	if strings.Contains(logs.String(), `reason="stdio MCP command stdin write failed"`) ||
		strings.Contains(logs.String(), "file already closed") {
		t.Fatalf("stdio deadline closed shared transport:\n%s", logs.String())
	}
}

func runSimpleToolScenarioWithCommand(t *testing.T, commandArgs []string, extra ...harnesspkg.HarnessOption) {
	t.Helper()

	const (
		toolRequestID = "cmd-tool"
		callID        = "tool-1"
		userName      = "Ada"
	)
	toolCommand := mocktunnelservice.CommandResponse{
		Command: mocktunnelservice.NewCommand(
			toolRequestID,
			json.RawMessage(`{
				"jsonrpc":"2.0",
				"id":"`+callID+`",
				"method":"tools/call",
				"params":{
					"name":"echo",
					"arguments":{
						"name":"`+userName+`"
					}
				}
			}`),
			nil,
		),
		ExpectedResponses: []mocktunnelservice.ExpectedResponse{{
			RequestID: toolRequestID,
			Assert: func(tb testing.TB, resp mocktunnelservice.ReceivedResponse) {
				if tb != nil {
					tb.Helper()
				}
				target := tb
				if target == nil {
					target = t
				}
				if resp.ResponseType != string(wiretypes.ResponsePayloadJSONRPC) {
					target.Fatalf("tool call response type mismatch: got %q", resp.ResponseType)
				}
				if resp.ResponseCode != http.StatusOK {
					target.Fatalf("tool call response code mismatch: %d", resp.ResponseCode)
				}
				if len(resp.JSONResponse) == 0 {
					target.Fatalf("tool call missing resp_json payload")
				}
			},
		}},
	}

	options := []harnesspkg.HarnessOption{
		harnesspkg.WithClientConfig(func(cfg *config.Config) {
			cfg.Logging.Level = slog.LevelDebug
		}),
		harnesspkg.WithMCPCommand(commandArgs),
		harnesspkg.WithControlPlaneOptions(
			mocktunnelservice.WithInitializationPhaseCommandsWithoutSessionHeaders(),
			mocktunnelservice.WithCommandResponses(toolCommand),
		),
	}

	h := harnesspkg.NewHarness(t, append(options, extra...)...)
	h.ExecuteScenarious(t)

	matched := h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched)
	if len(matched) != 3 {
		t.Fatalf("expected three matched responses (initialize, initialized, tool); got %d", len(matched))
	}
	delivered := h.ControlPlane.DeliveredCommands()
	if len(delivered) != 3 {
		t.Fatalf("expected three delivered commands; got %d", len(delivered))
	}
	var toolResponse mocktunnelservice.ReceivedResponse
	for _, resp := range matched {
		if resp.RequestID == toolRequestID {
			toolResponse = resp
			break
		}
	}
	if toolResponse.RequestID == "" {
		t.Fatalf("tool response for %s not recorded", toolRequestID)
	}
	var rpcPayload struct {
		ID     string `json:"id"`
		Result struct {
			StructuredContent map[string]any `json:"structuredContent"`
		} `json:"result"`
	}
	if err := json.Unmarshal(toolResponse.JSONResponse, &rpcPayload); err != nil {
		t.Fatalf("decode tool response payload: %v", err)
	}
	require.Equal(t, callID, rpcPayload.ID)
	msg, _ := rpcPayload.Result.StructuredContent["message"].(string)
	expectedMessage := fmt.Sprintf("hello %s", userName)
	if msg != expectedMessage {
		t.Fatalf("unexpected tool response message: got %q want %q", msg, expectedMessage)
	}
}

func withResponseTimeout(t testing.TB, command json.RawMessage, timeout string) json.RawMessage {
	t.Helper()
	var payload map[string]any
	if err := json.Unmarshal(command, &payload); err != nil {
		t.Fatalf("decode command payload: %v", err)
	}
	payload["response_timeout"] = timeout
	encoded, err := json.Marshal(payload)
	if err != nil {
		t.Fatalf("encode command payload: %v", err)
	}
	return encoded
}

// Exercise the production Fx graph and physical child, distinguishing the
// selected forwarding implementation by the actual downstream JSON-RPC ID.
func TestHarnessStdioRealFxModeSelection(t *testing.T) {
	for _, mode := range []string{"", "serialized", "multiplexed"} {
		name := mode
		if name == "" {
			name = "default"
		}
		t.Run(name, func(t *testing.T) {
			raw := filepath.Join(t.TempDir(), "raw.jsonl")
			pid := filepath.Join(t.TempDir(), "pid")
			args := append([]string{"env", "MOCK_MCP_RAW_MESSAGE_LOG=" + raw, "MOCK_MCP_PID_LOG=" + pid}, mockmcpserver.StdioServerCommand(t)...)
			runSimpleToolScenarioWithCommand(t, args, harnesspkg.WithClientConfig(func(cfg *config.Config) {
				if mode != "" {
					cfg.MCP.StdioForwardingMode = mode
				}
				cfg.MCP.MaxConcurrentRequests = 1
			}))
			data, err := os.ReadFile(raw)
			require.NoError(t, err)
			calls := 0
			for _, line := range strings.Split(strings.TrimSpace(string(data)), "\n") {
				var request struct {
					Method string `json:"method"`
					ID     string `json:"id"`
					Params struct {
						Meta map[string]json.RawMessage `json:"_meta"`
					} `json:"params"`
				}
				var envelope map[string]json.RawMessage
				require.NoError(t, json.Unmarshal([]byte(line), &envelope))
				if string(envelope["method"]) == `"initialize"` {
					var init struct {
						Params struct {
							Meta map[string]json.RawMessage `json:"_meta"`
						} `json:"params"`
					}
					require.NoError(t, json.Unmarshal([]byte(line), &init))
					wantMode := mode
					if wantMode == "" {
						wantMode = "serialized"
					}
					var gotMode string
					require.NoError(t, json.Unmarshal(init.Params.Meta["terminal-toolkit/stdioForwardingMode"], &gotMode))
					require.Equal(t, wantMode, gotMode)
				}
				if string(envelope["method"]) != `"tools/call"` {
					continue
				}
				require.NoError(t, json.Unmarshal([]byte(line), &request))
				calls++
				require.NotContains(t, request.Params.Meta, "terminal-toolkit/stdioForwardingMode")
				if mode == "multiplexed" {
					require.True(t, strings.HasPrefix(request.ID, "mux-"), request.ID)
				} else {
					require.Equal(t, "tool-1", request.ID)
				}
			}
			require.Equal(t, 1, calls)
			pids, err := os.ReadFile(pid)
			require.NoError(t, err)
			require.Len(t, strings.Fields(string(pids)), 1)
		})
	}
}

func TestHarnessStdioRealFxInitialization(t *testing.T) {
	for _, shim := range []bool{false, true} {
		t.Run(fmt.Sprintf("shim_%t", shim), func(t *testing.T) {
			commands := []mocktunnelservice.CommandResponse{
				stdioGuardToolCommand(t, "before-initialize", false, http.StatusConflict),
				stdioGuardInitializeCommand(t),
			}
			if !shim {
				commands = append(commands, stdioGuardToolCommand(t, "before-initialized", false, http.StatusConflict), stdioGuardInitializedCommand(t))
			}
			commands = append(commands, stdioGuardToolCommand(t, "after-initialized", false, http.StatusOK))
			runStdioInitializationGuardScenario(t, shim, true, commands, "initialize\nnotifications/initialized\ntools/call\n", "multiplexed")
		})
	}
	t.Run("modern-does-not-open-legacy-gate", func(t *testing.T) {
		runStdioInitializationGuardScenario(t, false, false, []mocktunnelservice.CommandResponse{
			stdioGuardToolCommand(t, "modern", true, http.StatusOK),
			stdioGuardToolCommand(t, "legacy", false, http.StatusConflict),
		}, "tools/call\n", "multiplexed")
	})
}

// The child cannot reply to the first request until the second reaches its
// stdin. This proves overlap without sleeps or timing-based assertions.
func TestHarnessStdioRealFxConcurrentRouting(t *testing.T)  { runRealFxConcurrentRouting(t, false) }
func TestHarnessStdioRealFxActiveCancellation(t *testing.T) { runRealFxConcurrentRouting(t, true) }
func TestHarnessStdioRealFxConcurrentPreservation(t *testing.T) {
	runRealFxConcurrentRouting(t, false, true)
}

func TestHarnessStdioRealFxOversizedRestoredResponse(t *testing.T) {
	runRealFxConcurrentRouting(t, false, false, true)
}

func TestHarnessStdioRealFxLogicalOverflowRecovery(t *testing.T) {
	runRealFxConcurrentRouting(t, false, false, true, false, false, true)
}

func TestHarnessStdioRealFxWarningAck(t *testing.T) {
	runRealFxConcurrentRouting(t, false, false, false, true, true)
}

func TestHarnessStdioRealFxProgressOrdering(t *testing.T) {
	runRealFxConcurrentRouting(t, false, false, false, true)
}

func runRealFxConcurrentRouting(t *testing.T, cancelPending bool, preservation ...bool) {
	preserve := len(preservation) > 0 && preservation[0]
	oversized := len(preservation) > 1 && preservation[1]
	progress := len(preservation) > 2 && preservation[2]
	warning := len(preservation) > 3 && preservation[3]
	recovery := len(preservation) > 4 && preservation[4]
	recoveredAfter := make(chan struct{})
	originalID := strings.Repeat("b", 4096)
	raw := filepath.Join(t.TempDir(), "requests.jsonl")
	gate, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)
	defer gate.Close()
	released := make(chan struct{})
	go func() {
		c, e := gate.Accept()
		if e != nil {
			return
		}
		defer c.Close()
		<-released
		_, _ = c.Write([]byte{1})
	}()
	defer func() {
		select {
		case <-released:
		default:
			close(released)
		}
	}()
	betaPosted := make(chan struct{})
	commands := make([]mocktunnelservice.CommandResponse, 0, 3)
	for _, name := range []string{"alpha", "beta"} {
		payload := json.RawMessage(fmt.Sprintf(`{"jsonrpc":"2.0","id":"shared","method":"tools/call","params":{"name":"echo","arguments":{"name":%q},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}}`, name))
		if progress {
			payload = json.RawMessage(strings.Replace(string(payload), `"_meta":{`, `"_meta":{"progressToken":"shared-token",`, 1))
		}
		if oversized && name == "beta" {
			payload = json.RawMessage(strings.Replace(string(payload), `"id":"shared"`, fmt.Sprintf(`"id":%q`, originalID), 1))
		}
		commands = append(commands, mocktunnelservice.CommandResponse{Command: mocktunnelservice.NewCommand(name, payload, http.Header{"Mcp-Session-Id": []string{name}}), ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: name, Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			require.Equal(tb, http.StatusOK, r.ResponseCode)
			if recovery && name == "alpha" {
				defer close(recoveredAfter)
			}
			if name == "beta" {
				if cancelPending {
					defer close(betaPosted)
				} else {
					defer close(released)
				}
			}
			if oversized && name == "beta" {
				var response struct {
					ID     string
					Result json.RawMessage
					Error  *struct {
						Message string
						Code    int
					}
				}
				require.NoError(tb, json.Unmarshal(r.JSONResponse, &response))
				require.Equal(tb, originalID, response.ID)
				require.Empty(tb, response.Result)
				require.NotNil(tb, response.Error)
				require.Contains(tb, response.Error.Message, "mailbox size limit")
			} else if preserve && name == "beta" {
				require.JSONEq(tb, `{"jsonrpc":"2.0","id":"shared","error":{"code":-32017,"message":"beta failure","data":{"nested":{"values":[1,null,true,"beta"]}}}}`, string(r.JSONResponse))
			} else {
				require.JSONEq(tb, fmt.Sprintf(`{"jsonrpc":"2.0","id":"shared","result":{"structuredContent":{"message":%q}}}`, name), string(r.JSONResponse))
			}
		}}}})
		if warning {
			commands[len(commands)-1].Command = withResponseTimeout(t, commands[len(commands)-1].Command, "12s")
		}
		if progress {
			slot := &commands[len(commands)-1]
			slot.ExpectedResponses = append([]mocktunnelservice.ExpectedResponse{{RequestID: name, Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
				require.Equal(tb, http.StatusOK, r.ResponseCode)
				require.Equal(tb, string(wiretypes.ResponsePayloadJSONRPCNotify), r.ResponseType)
				require.JSONEq(tb, fmt.Sprintf(`{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"shared-token","progress":1,"message":%q}}`, name), string(r.JSONResponse))
			}}}, slot.ExpectedResponses...)
		}
	}
	if recovery {
		payload := json.RawMessage(`{"jsonrpc":"2.0","id":"shared","method":"tools/call","params":{"name":"echo","arguments":{"name":"gamma"},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}}`)
		commands = append(commands, mocktunnelservice.CommandResponse{DeliverAfter: recoveredAfter, Command: mocktunnelservice.NewCommand("gamma", payload, nil), ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: "gamma", Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			require.Equal(tb, http.StatusOK, r.ResponseCode)
			require.JSONEq(tb, `{"jsonrpc":"2.0","id":"shared","result":{"structuredContent":{"message":"gamma"}}}`, string(r.JSONResponse))
		}}}})
	}

	if cancelPending {
		commands = append(commands, mocktunnelservice.CommandResponse{
			DeliverAfter: betaPosted,
			Command:      mocktunnelservice.NewCommand("cancel", json.RawMessage(`{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":"shared"}}`), http.Header{"Mcp-Session-Id": []string{"beta"}}),
			ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: "cancel", Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
				defer close(released)
				require.Equal(tb, http.StatusBadGateway, r.ResponseCode)
				require.Equal(tb, string(wiretypes.ResponsePayloadNotifyAck), r.ResponseType)
				require.Empty(tb, r.JSONResponse)
			}}},
		})
	}
	for i := range commands {
		var envelope map[string]json.RawMessage
		require.NoError(t, json.Unmarshal(commands[i].Command, &envelope))
		token, err := json.Marshal(fmt.Sprintf("opaque-shard-%d", i))
		require.NoError(t, err)
		envelope["shard_token"] = token
		commands[i].Command, err = json.Marshal(envelope)
		require.NoError(t, err)
	}
	childArgs := []string{os.Args[0], "-test.run=^TestRealFxConcurrentChild$", "--", raw, gate.Addr().String()}
	if warning {
		childArgs[1] = "-test.run=^TestRealFxWarningChild$"
	} else if progress {
		childArgs[1] = "-test.run=^TestRealFxProgressChild$"
	} else if oversized {
		childArgs[1] = "-test.run=^TestRealFxOversizedChild$"
	} else if preserve {
		childArgs[1] = "-test.run=^TestRealFxPreservationChild$"
	}
	opts := []harnesspkg.HarnessOption{harnesspkg.WithMCPCommand(childArgs)}
	if warning {
		opts = append(opts, harnesspkg.WithScenarioTimeout(8*time.Second))
	}
	opts = append(opts, harnesspkg.WithClientConfig(func(cfg *config.Config) {
		cfg.MCP.StdioForwardingMode = "multiplexed"
		cfg.MCP.MaxConcurrentRequests = 2
	}), harnesspkg.WithControlPlaneOptions(mocktunnelservice.WithConcurrentCommands(), mocktunnelservice.WithStrictShardMatching(), mocktunnelservice.WithCommandResponses(commands...)))
	h := harnesspkg.NewHarness(t, opts...)
	h.ExecuteScenarious(t)
	data, err := os.ReadFile(raw)
	require.NoError(t, err)
	var order []string
	var ids []string
	var pids []int
	for _, line := range strings.Split(strings.TrimSpace(string(data)), "\n") {
		var r struct {
			ID     string
			PID    int
			Params struct{ Arguments struct{ Name string } }
		}
		require.NoError(t, json.Unmarshal([]byte(line), &r))
		order = append(order, r.Params.Arguments.Name)
		ids = append(ids, r.ID)
		pids = append(pids, r.PID)
	}
	if recovery {
		require.Len(t, order, 3)
		require.Positive(t, pids[0])
		require.Equal(t, pids[0], pids[1])
		require.Equal(t, pids[0], pids[2])
		require.Equal(t, "gamma", order[2])
		require.NotEqual(t, ids[2], ids[0])
		require.NotEqual(t, ids[2], ids[1])
		order = order[:2]
	}
	require.ElementsMatch(t, []string{"alpha", "beta"}, order)
	require.NotEqual(t, ids[0], ids[1])
	for _, id := range ids {
		require.True(t, strings.HasPrefix(id, "mux-"))
	}
	require.Empty(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchUnexpected))
	replies := h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched)
	if recovery {
		require.Len(t, replies, 3)
		require.Equal(t, "gamma", replies[2].RequestID)
		replies = replies[:2]
	}
	if cancelPending {
		require.Len(t, replies, 3)
		require.Equal(t, "cancel", replies[1].RequestID)
	} else if progress {
		require.Len(t, replies, 4)
		require.Equal(t, "beta", replies[1].RequestID)
		require.Equal(t, "alpha", replies[2].RequestID)
	} else {
		require.Len(t, replies, 2)
	}
	// Alpha cannot be emitted until the beta POST has been observed.
	require.Equal(t, "beta", replies[0].RequestID)
	require.Equal(t, "alpha", replies[len(replies)-1].RequestID)
}
func TestRealFxConcurrentChild(t *testing.T)   { runRealFxConcurrentChild(false, false, false, false) }
func TestRealFxPreservationChild(t *testing.T) { runRealFxConcurrentChild(true, false, false, false) }
func TestRealFxOversizedChild(t *testing.T)    { runRealFxConcurrentChild(false, true, false, false) }
func TestRealFxProgressChild(t *testing.T)     { runRealFxConcurrentChild(false, false, true, false) }
func TestRealFxWarningChild(t *testing.T)      { runRealFxConcurrentChild(false, false, true, true) }
func runRealFxConcurrentChild(preserve, oversized, progress, warning bool) {
	if len(os.Args) < 3 || os.Args[len(os.Args)-3] != "--" {
		return
	}
	file, err := os.OpenFile(os.Args[len(os.Args)-2], os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0600)
	if err != nil {
		os.Exit(2)
	}
	scanner := bufio.NewScanner(os.Stdin)
	type request struct {
		ID     string
		Method string
		Params struct {
			Arguments struct{ Name string }
			RequestID string `json:"requestId"`
		}
	}
	var requests []request
	warnings := map[string]bool{}
	for scanner.Scan() {
		var r request
		if json.Unmarshal(scanner.Bytes(), &r) != nil {
			os.Exit(3)
		}
		if warning && r.Method == "notifications/tunnel/response_timeout_warning" {
			warnings[r.Params.RequestID] = true
			fmt.Printf(`{"jsonrpc":"2.0","method":"notifications/tunnel/response_timeout_ack","params":{"requestId":%q}}`+"\n", r.Params.RequestID)
		} else {
			var record map[string]json.RawMessage
			if json.Unmarshal(scanner.Bytes(), &record) != nil {
				os.Exit(3)
			}
			record["pid"], _ = json.Marshal(os.Getpid())
			line, e := json.Marshal(record)
			if e != nil {
				os.Exit(3)
			}
			if _, err = file.Write(append(line, '\n')); err != nil {
				os.Exit(4)
			}
			if oversized && r.Params.Arguments.Name == "gamma" {
				fmt.Printf(`{"jsonrpc":"2.0","id":%q,"result":{"structuredContent":{"message":"gamma"}}}`+"\n", r.ID)
				continue
			}
			requests = append(requests, r)
		}
		if len(requests) == 2 && (!warning || (warnings[requests[0].ID] && warnings[requests[1].ID])) {
			for _, name := range []string{"beta", "alpha"} {
				if name == "alpha" {
					c, e := net.Dial("tcp", os.Args[len(os.Args)-1])
					if e != nil {
						os.Exit(5)
					}
					_, e = c.Read(make([]byte, 1))
					c.Close()
					if e != nil {
						os.Exit(6)
					}
				}
				for _, r := range requests {
					if r.Params.Arguments.Name == name {
						if progress {
							fmt.Printf(`{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":%q,"progress":1,"message":%q}}`+"\n", r.ID, name)
						}
						if oversized && name == "beta" {
							fmt.Printf(`{"jsonrpc":"2.0","id":%q,"result":"%s"}`+"\n", r.ID, strings.Repeat("x", 16*1024*1024-128))
						} else if preserve && name == "beta" {
							fmt.Printf(`{"jsonrpc":"2.0","id":%q,"error":{"code":-32017,"message":"beta failure","data":{"nested":{"values":[1,null,true,"beta"]}}}}`+"\n", r.ID)
						} else {
							fmt.Printf("{\"jsonrpc\":\"2.0\",\"id\":%q,\"result\":{\"structuredContent\":{\"message\":%q}}}\n", r.ID, name)
						}
					}
				}
			}
			requests = nil
		}
	}
	file.Close()
	os.Exit(0)
}

func TestHarnessStdioRealFxCancellationAck(t *testing.T) {
	for _, session := range []string{"owner", "other"} {
		t.Run(session, func(t *testing.T) {
			cancel := mocktunnelservice.CommandResponse{
				Command: mocktunnelservice.NewCommand("cancel", json.RawMessage(`{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":"tool-1"}}`), http.Header{"Mcp-Session-Id": []string{session}}),
				ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: "cancel", Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
					require.Equal(tb, http.StatusBadGateway, r.ResponseCode)
					require.Equal(tb, string(wiretypes.ResponsePayloadNotifyAck), r.ResponseType)
					require.Empty(tb, r.JSONResponse)
				}}},
			}
			before := stdioGuardToolCommand(t, "before-cancel", true, http.StatusOK)
			after := stdioGuardToolCommand(t, "after-cancel", true, http.StatusOK)
			for _, cmd := range []*mocktunnelservice.CommandResponse{&before, &after} {
				var raw map[string]json.RawMessage
				require.NoError(t, json.Unmarshal(cmd.Command, &raw))
				raw["headers"] = json.RawMessage(`{"Mcp-Session-Id":["owner"]}`)
				cmd.Command, _ = json.Marshal(raw)
			}
			runStdioInitializationGuardScenario(t, false, false, []mocktunnelservice.CommandResponse{
				before, cancel, after,
			}, "tools/call\ntools/call\n", "multiplexed")
		})
	}
}

func TestHarnessStdioRealFxSaturation(t *testing.T) {
	gate, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)
	defer gate.Close()
	raw := filepath.Join(t.TempDir(), "requests")
	commands := []mocktunnelservice.CommandResponse{}
	for _, name := range []string{"alpha", "beta", "gamma"} {
		payload := json.RawMessage(fmt.Sprintf(`{"jsonrpc":"2.0","id":"shared","method":"tools/call","params":{"name":"echo","arguments":{"name":%q},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"}}}}`, name))
		commands = append(commands, mocktunnelservice.CommandResponse{Command: mocktunnelservice.NewCommand(name, payload, nil), ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: name, Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			require.Equal(tb, http.StatusOK, r.ResponseCode)
			require.JSONEq(tb, fmt.Sprintf(`{"jsonrpc":"2.0","id":"shared","result":{"structuredContent":{"message":%q}}}`, name), string(r.JSONResponse))
		}}}})
	}
	h := harnesspkg.NewHarness(t, harnesspkg.WithMCPCommand([]string{os.Args[0], "-test.run=^TestRealFxSaturationChild$", "--", raw, gate.Addr().String()}), harnesspkg.WithClientConfig(func(cfg *config.Config) {
		cfg.MCP.StdioForwardingMode = "multiplexed"
		cfg.MCP.MaxConcurrentRequests = 2
	}), harnesspkg.WithControlPlaneOptions(mocktunnelservice.WithConcurrentCommands(), mocktunnelservice.WithCommandResponses(commands...)), harnesspkg.WithAfterClientStart(func(h *harnesspkg.Harness) {
		require.NoError(t, gate.(*net.TCPListener).SetDeadline(time.Now().Add(time.Second)))
		c, e := gate.Accept()
		require.NoError(t, e)
		defer c.Close()
		require.Eventually(t, func() bool {
			d := h.DispatcherHealth.Snapshot(time.Now()).Details.(healthstate.DispatcherDetails)
			q := h.QueueHealth.Snapshot(time.Now()).Details.(healthstate.QueueDetails)
			return d.Active == 2 && d.PoolLimit == 2 && d.Completed == 0 && q.Dequeued >= 3
		}, time.Second, time.Millisecond)
		data, e := os.ReadFile(raw)
		require.NoError(t, e)
		require.Len(t, strings.Fields(string(data)), 2)
		_, e = c.Write([]byte{1})
		require.NoError(t, e)
	}))
	h.ExecuteScenarious(t)
	data, err := os.ReadFile(raw)
	require.NoError(t, err)
	require.ElementsMatch(t, []string{"alpha", "beta", "gamma"}, strings.Fields(string(data)))
	require.Len(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched), 3)
}

func TestRealFxSaturationChild(t *testing.T) {
	if len(os.Args) < 3 || os.Args[len(os.Args)-3] != "--" {
		return
	}
	f, e := os.Create(os.Args[len(os.Args)-2])
	if e != nil {
		os.Exit(2)
	}
	scanner := bufio.NewScanner(os.Stdin)
	type request struct {
		ID     string
		Params struct{ Arguments struct{ Name string } }
	}
	var pending []request
	for scanner.Scan() {
		var r request
		if json.Unmarshal(scanner.Bytes(), &r) != nil {
			os.Exit(3)
		}
		fmt.Fprintln(f, r.Params.Arguments.Name)
		pending = append(pending, r)
		if len(pending) == 1 && r.Params.Arguments.Name != "gamma" {
			continue
		}
		if len(pending) == 2 {
			c, e := net.Dial("tcp", os.Args[len(os.Args)-1])
			if e != nil {
				os.Exit(4)
			}
			_, e = c.Read(make([]byte, 1))
			c.Close()
			if e != nil {
				os.Exit(5)
			}
		}
		for _, r := range pending {
			fmt.Printf("{\"jsonrpc\":\"2.0\",\"id\":%q,\"result\":{\"structuredContent\":{\"message\":%q}}}\n", r.ID, r.Params.Arguments.Name)
		}
		pending = nil
	}
	f.Close()
	os.Exit(0)
}

func TestHarnessStdioRealFxActiveShutdown(t *testing.T) {
	raw := filepath.Join(t.TempDir(), "invocations")
	cmd := stdioGuardToolCommand(t, "pending-shutdown", true, http.StatusOK)
	cmd.ExpectedResponses = nil
	cmd.NoResponseExpected = true
	args := append([]string{"env", "MOCK_MCP_INVOCATION_LOG=" + raw, "MOCK_MCP_DROP_RESPONSE_NAME=Ada"}, mockmcpserver.StdioServerCommand(t)...)
	h := harnesspkg.NewHarness(t, harnesspkg.WithMCPCommand(args), harnesspkg.WithClientConfig(func(cfg *config.Config) {
		cfg.MCP.StdioForwardingMode = "multiplexed"
		cfg.MCP.MaxConcurrentRequests = 1
	}), harnesspkg.WithControlPlaneOptions(mocktunnelservice.WithCommandResponses(cmd)), harnesspkg.WithBeforeClientStop(func(h *harnesspkg.Harness) {
		require.Eventually(t, func() bool {
			b, e := os.ReadFile(raw)
			d := h.DispatcherHealth.Snapshot(time.Now()).Details.(healthstate.DispatcherDetails)
			return e == nil && len(b) > 0 && d.Active == 1 && d.Completed == 0
		}, time.Second, time.Millisecond)
	}))
	h.ExecuteScenarious(t)
	d := h.DispatcherHealth.Snapshot(time.Now()).Details.(healthstate.DispatcherDetails)
	require.Zero(t, d.Active)
	require.False(t, d.Accepting)
	require.EqualValues(t, 1, d.Completed)
	require.Empty(t, h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched))
}

func TestP12RealFxControlPlaneInitialize(t *testing.T) {
	for _, withOwner := range []bool{false, true} {
		t.Run(fmt.Sprintf("session=%t", withOwner), func(t *testing.T) {
			var headers http.Header
			if withOwner {
				headers = http.Header{"Mcp-Session-Id": []string{"p12-owner"}}
			}
			runP12RealFxControlPlaneInitialize(t, headers)
		})
	}
}

func runP12RealFxControlPlaneInitialize(t *testing.T, headers http.Header) {
	commands := []mocktunnelservice.CommandResponse{}
	for i, deadline := range []string{"2026-12-23T06:14:33.697589909Z", "2026-12-23T06:15:33.697589909Z"} {
		name := fmt.Sprintf("p12-init-%d", i)
		payload := json.RawMessage(`{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"_meta":{"terminal-toolkit/responseDeadline":{"deadline":"` + deadline + `","remainingMs":119496,"timeoutMs":119497}},"capabilities":{"experimental":{"openai/visibility":{"enabled":true}},"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":["text/html;profile=mcp-app"]}}},"clientInfo":{"name":"openai-mcp","version":"1.0.0"},"protocolVersion":"2025-11-25"}}`)
		// Reproduce the hosted Codex -> OpenAI MCP client transition.
		if i == 0 {
			payload = json.RawMessage(strings.Replace(string(payload), `"name":"openai-mcp"`, `"name":"openai-mcp (Codex)"`, 1))
			payload = json.RawMessage(strings.Replace(string(payload), `"mimeTypes":["text/html;profile=mcp-app"]}`, `"mimeTypes":["text/html;profile=mcp-app"]},"openai/form":{}`, 1))
		}
		commands = append(commands, mocktunnelservice.CommandResponse{Command: withResponseTimeout(t, mocktunnelservice.NewCommand(name, payload, headers), "30s"), ExpectedResponses: []mocktunnelservice.ExpectedResponse{{RequestID: name, Assert: func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			require.Equal(tb, http.StatusOK, r.ResponseCode)
			var envelope struct {
				ID     json.RawMessage `json:"id"`
				Result json.RawMessage `json:"result"`
				Error  json.RawMessage `json:"error"`
			}
			require.NoError(tb, json.Unmarshal(r.JSONResponse, &envelope))
			require.Equal(tb, "0", string(envelope.ID))
			require.NotEmpty(tb, envelope.Result)
			require.Empty(tb, envelope.Error)
		}}}})
	}
	commands = append(commands, stdioGuardToolCommand(t, "p12-tool", false, http.StatusOK))
	runStdioInitializationGuardScenario(t, true, true, commands, "initialize\nnotifications/initialized\ntools/call\n", "multiplexed")
}
