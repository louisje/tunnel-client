//go:build !windows

package e2e_test

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/openai/tunnel-client/pkg/config"
	harnesspkg "github.com/openai/tunnel-client/testsupport/e2e"
	"github.com/openai/tunnel-client/testsupport/mockmcpserver"
	"github.com/openai/tunnel-client/testsupport/mocktunnelservice"
	"github.com/stretchr/testify/require"
)

func TestHarnessStdioRestartsChildAfterSuccessfulToolResponse(t *testing.T) {
	t.Parallel()
	runStdioRestartScenario(t, "")
}

func TestHarnessStdioRealFxRestart(t *testing.T) { runStdioRestartScenario(t, "multiplexed") }

func TestHarnessStdioRealFxPendingRestart(t *testing.T) {
	runStdioRestartScenario(t, "multiplexed", true)
}

func TestHarnessStdioRealFxOversizedPhysicalRestart(t *testing.T) {
	runStdioRestartScenario(t, "multiplexed", true, true)
}

func runStdioRestartScenario(t *testing.T, mode string, pending ...bool) {
	pendingExit := len(pending) > 0 && pending[0]
	physicalOversize := len(pending) > 1 && pending[1]
	t.Helper()
	dir := t.TempDir()
	startupPipe := filepath.Join(dir, "child-startup.pipe")
	if err := syscall.Mkfifo(startupPipe, 0o600); err != nil {
		t.Fatalf("create child startup pipe: %v", err)
	}
	exitPipe := filepath.Join(dir, "child-exit.pipe")
	if err := syscall.Mkfifo(exitPipe, 0o600); err != nil {
		t.Fatalf("create child exit pipe: %v", err)
	}
	// Hold both ends open so the first child can wait at the exit gate and
	// the release byte remains available even if it has not opened the FIFO.
	exitGate, err := os.OpenFile(exitPipe, os.O_RDWR, 0)
	if err != nil {
		t.Fatalf("open child exit pipe: %v", err)
	}
	defer func() { _ = exitGate.Close() }()
	messageLog := filepath.Join(dir, "stdio-messages.log")
	invocationLog := filepath.Join(dir, "stdio-invocations.log")
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	// Keep a writer open across child restarts so closing one child's writer
	// cannot make the next PID read see EOF.
	startup, err := os.OpenFile(startupPipe, os.O_RDWR, 0)
	if err != nil {
		t.Fatalf("open child startup pipe: %v", err)
	}
	startupReader := bufio.NewReader(startup)
	childStarts := make(chan struct {
		pid int
		err error
	}, 2)
	startupReaderDone := make(chan struct{})
	go func() {
		defer close(startupReaderDone)
		for range 2 {
			if ctx.Err() != nil {
				return
			}
			line, readErr := startupReader.ReadString('\n')
			if ctx.Err() != nil {
				return
			}
			if readErr != nil {
				childStarts <- struct {
					pid int
					err error
				}{err: readErr}
				return
			}
			pid, err := strconv.Atoi(strings.TrimSpace(line))
			childStarts <- struct {
				pid int
				err error
			}{pid: pid, err: err}
			if err != nil {
				return
			}
		}
	}()
	t.Cleanup(func() {
		cancel()
		// Wake a reader waiting for a child that never started. Use the held
		// descriptor so cleanup cannot race another FIFO open or writer close.
		_, _ = startup.WriteString("0\n")
		select {
		case <-startupReaderDone:
		case <-time.After(time.Second):
			t.Errorf("child startup reader did not stop after cleanup")
		}
		_ = startup.Close()
	})

	firstResponsePosted := make(chan struct{})
	replacementReady := make(chan struct{})
	firstTool := stdioRestartToolCommand(t, "first-tool", "first")
	if pendingExit {
		firstTool.ExpectedResponses[0].Assert = func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			if r.ResponseCode != http.StatusBadGateway {
				tb.Fatalf("pending response status = %d: %s", r.ResponseCode, r.JSONResponse)
			}
			var envelope struct {
				ID    string
				Error *struct{ Code int }
			}
			if err := json.Unmarshal(r.JSONResponse, &envelope); err != nil || envelope.ID != "tool-first-tool" || envelope.Error == nil {
				tb.Fatalf("pending response envelope: %s", r.JSONResponse)
			}
		}
	}
	firstTool.ExpectedResponses[0].PostProcess = func(mocktunnelservice.ReceivedResponse, mocktunnelservice.SharedStorage) {
		close(firstResponsePosted)
	}
	beforeInitialize := stdioGuardToolCommand(t, "replacement-before-initialize", false, http.StatusConflict)
	beforeInitialize.DeliverAfter = replacementReady
	secondTool := stdioRestartToolCommand(t, "second-tool", "second")
	if pendingExit {
		secondTool.ExpectedResponses[0].Assert = func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
			if r.ResponseCode != http.StatusOK {
				tb.Fatalf("replacement error status = %d: %s", r.ResponseCode, r.JSONResponse)
			}
			var got, want any
			if json.Unmarshal(r.JSONResponse, &got) != nil || json.Unmarshal([]byte(`{"jsonrpc":"2.0","id":"tool-second-tool","error":{"code":-32001,"message":"fixture","data":{"detail":[1,"two"]}}}`), &want) != nil || !reflect.DeepEqual(got, want) {
				tb.Fatalf("replacement error envelope: %s", r.JSONResponse)
			}
		}
	}
	commands := []mocktunnelservice.CommandResponse{
		stdioGuardInitializeCommand(t),
		stdioGuardInitializedCommand(t),
		firstTool,
		beforeInitialize,
		stdioGuardInitializeCommand(t),
		stdioGuardToolCommand(t, "replacement-before-initialized", false, http.StatusConflict),
		stdioGuardInitializedCommand(t),
		secondTool,
	}

	nextPID := func() int {
		t.Helper()
		select {
		case started := <-childStarts:
			if started.err != nil {
				t.Fatalf("read child startup PID: %v", started.err)
			}
			return started.pid
		case <-ctx.Done():
			t.Fatalf("wait for child startup PID: %v", ctx.Err())
			return 0
		}
	}
	commandArgs := append([]string{
		"env",
		"MOCK_MCP_REQUIRE_INITIALIZED=1",
		"MOCK_MCP_EXIT_AFTER_RESPONSE_NAME=first",
		"MOCK_MCP_EXIT_GATE_PIPE=" + exitPipe,
		"MOCK_MCP_STARTUP_PIPE=" + startupPipe,
		"MOCK_MCP_MESSAGE_LOG=" + messageLog,
		"MOCK_MCP_RAW_MESSAGE_LOG=" + filepath.Join(dir, "raw.jsonl"),
		"MOCK_MCP_INVOCATION_LOG=" + invocationLog,
	}, mockmcpserver.StdioServerCommand(t)...)
	if physicalOversize {
		commandArgs = append([]string{"env", "MOCK_MCP_OVERSIZED_RESPONSE_NAME=first", "MOCK_MCP_ERROR_RESPONSE_NAME=second"}, commandArgs...)
	} else if pendingExit {
		commandArgs = append([]string{"env", "MOCK_MCP_EXIT_WITHOUT_RESPONSE_NAME=first", "MOCK_MCP_ERROR_RESPONSE_NAME=second"}, commandArgs...)
	}
	opts := []mocktunnelservice.Option{}
	if mode == "multiplexed" {
		for i := range commands {
			var envelope map[string]json.RawMessage
			require.NoError(t, json.Unmarshal(commands[i].Command, &envelope))
			id := fmt.Sprintf("generation-command-%d", i)
			envelope["request_id"], _ = json.Marshal(id)
			envelope["shard_token"], _ = json.Marshal(fmt.Sprintf("generation-shard-%d", i))
			commands[i].Command, err = json.Marshal(envelope)
			require.NoError(t, err)
			commands[i].ExpectedResponses[0].RequestID = id
			if i == 0 || i == 4 {
				original := commands[i].ExpectedResponses[0].Assert
				commands[i].ExpectedResponses[0].Assert = func(tb testing.TB, r mocktunnelservice.ReceivedResponse) {
					original(tb, r)
					require.JSONEq(tb, `{"jsonrpc":"2.0","id":"initialize-1","result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"bash","version":"0.0"}}}`, string(r.JSONResponse))
				}
			}
		}
		opts = append(opts, mocktunnelservice.WithStrictShardMatching())
	}
	opts = append(opts, mocktunnelservice.WithCommandResponses(commands...))
	h := harnesspkg.NewHarness(t,
		harnesspkg.WithMCPCommand(commandArgs),
		harnesspkg.WithClientConfig(func(cfg *config.Config) {
			if mode != "" {
				cfg.MCP.StdioForwardingMode = mode
				cfg.MCP.MaxConcurrentRequests = 1
			}
		}),
		harnesspkg.WithScenarioTimeout(10*time.Second),
		harnesspkg.WithControlPlaneOptions(opts...),
		harnesspkg.WithAfterClientStart(func(h *harnesspkg.Harness) {
			select {
			case <-firstResponsePosted:
			case <-ctx.Done():
				t.Fatalf("wait for first tool response: %v", ctx.Err())
			}
			if !pendingExit {
				if _, err := exitGate.WriteString("exit\n"); err != nil {
					t.Fatalf("release first child after posted tool response: %v", err)
				}
			}
			firstPID, secondPID := nextPID(), nextPID()
			if firstPID == secondPID {
				t.Fatalf("stdio child was not replaced: PID %d", firstPID)
			}
			client := h.PrimaryClient()
			if client == nil {
				t.Fatal("missing tunnel-client instance")
			}
			pollsAfterRestart := client.PollCount()
			if err := client.WaitForPolls(ctx, pollsAfterRestart+1); err != nil {
				t.Fatalf("same tunnel-client did not continue polling after child restart: %v", err)
			}
			close(replacementReady)
		}),
	)
	h.ExecuteScenarious(t)

	messages, err := os.ReadFile(messageLog)
	if err != nil {
		t.Fatalf("read stdio message log: %v", err)
	}
	if got, want := string(messages), "initialize\nnotifications/initialized\ntools/call\ninitialize\nnotifications/initialized\ntools/call\n"; got != want {
		t.Fatalf("stdio messages across both children = %q, want %q", got, want)
	}
	if mode == "multiplexed" {
		raw, err := os.ReadFile(filepath.Join(dir, "raw.jsonl"))
		require.NoError(t, err)
		initializes := 0
		for _, line := range strings.Split(strings.TrimSpace(string(raw)), "\n") {
			var msg struct {
				Method string `json:"method"`
				Params struct {
					Meta map[string]json.RawMessage `json:"_meta"`
				} `json:"params"`
			}
			require.NoError(t, json.Unmarshal([]byte(line), &msg))
			switch msg.Method {
			case "initialize":
				initializes++
				require.JSONEq(t, `"multiplexed"`, string(msg.Params.Meta["terminal-toolkit/stdioForwardingMode"]))
			case "tools/call":
				require.NotContains(t, msg.Params.Meta, "terminal-toolkit/stdioForwardingMode")
			}
		}
		require.Equal(t, 2, initializes)
	}
	invocations, err := os.ReadFile(invocationLog)
	if err != nil {
		t.Fatalf("read stdio invocation log: %v", err)
	}
	if got, want := string(invocations), "first-tool\nsecond-tool\n"; got != want {
		t.Fatalf("tool invocations (including possible replay) = %q, want %q", got, want)
	}
	if got := len(h.ControlPlane.ReceivedResponses(mocktunnelservice.ResponseMatchMatched)); got != len(commands) {
		t.Fatalf("posted responses = %d, want %d", got, len(commands))
	}
	if got := len(h.ControlPlane.DeliveredCommands()); got != len(commands) {
		t.Fatalf("delivered commands = %d, want %d", got, len(commands))
	}
}

func stdioRestartToolCommand(t *testing.T, requestID, name string) mocktunnelservice.CommandResponse {
	t.Helper()
	rpcID := "tool-" + requestID
	command := stdioGuardCommand(t, requestID, rpcID, json.RawMessage(fmt.Sprintf(`{
		"jsonrpc":"2.0","id":%q,"method":"tools/call",
		"params":{"name":"echo","arguments":{"name":%q,"request_id":%q}}
	}`, rpcID, name, requestID)), http.StatusOK)
	assertEnvelope := command.ExpectedResponses[0].Assert
	command.ExpectedResponses[0].Assert = func(tb testing.TB, response mocktunnelservice.ReceivedResponse) {
		assertEnvelope(tb, response)
		if !bytes.Contains(response.JSONResponse, []byte(`"message":"hello `+name+`"`)) {
			tb.Fatalf("%s tool response = %s, want hello %s", requestID, response.JSONResponse, name)
		}
	}
	return command
}
