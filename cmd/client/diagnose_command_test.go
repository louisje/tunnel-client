package main

import (
	"encoding/json"
	"fmt"
	"strings"
	"testing"

	"github.com/stretchr/testify/require"
)

func diagnoseFixture(t *testing.T, kind, input string) diagnosticSummary {
	t.Helper()
	out, stderr, err := executeCommandWithInput(t, map[string]string{"HOME": t.TempDir()}, input, "diagnose", kind)
	require.NoError(t, err)
	require.Empty(t, stderr)
	require.LessOrEqual(t, len(out), 512)
	require.NotContains(t, out, "SYNTHETIC_PRIVATE")
	require.NotContains(t, out, "demo-request-17")
	var s diagnosticSummary
	require.NoError(t, json.Unmarshal([]byte(out), &s))
	require.Equal(t, kind, s.Kind)
	require.NotEmpty(t, s.Next)
	return s
}

func TestDiagnoseDoctor(t *testing.T) {
	for id, want := range map[string]string{"profile_load": "configuration_error", "control_plane_api_key": "configuration_error", "mcp_server_reachable": "upstream_check_failed", "oauth_metadata": "upstream_check_failed", "health_listener": "listener_check_failed", "mcp_command_executable": "executable_unavailable", "SYNTHETIC_PRIVATE": "check_failed"} {
		data := fmt.Sprintf(`{"checks":[{"id":"%s","status":"FAIL","evidence":["SYNTHETIC_PRIVATE"],"summary":"SYNTHETIC_PRIVATE"}],"result":"fail","next":"SYNTHETIC_PRIVATE"}`, id)
		require.Equal(t, want, diagnoseFixture(t, "doctor", data).Status)
	}
}

func TestDiagnoseHealth(t *testing.T) {
	for _, tc := range []struct {
		live, ready         bool
		result, extra, want string
	}{
		{true, true, "ok", "", "ready"},
		{true, false, "fail", "", "not_ready"},
		{false, false, "fail", "", "health_check_failed"},
		{true, true, "fail", `,"control_plane_poll":{"ok":false}`, "poll_pending"},
		{true, true, "fail", `,"process":{"running":false,"error":"SYNTHETIC_PRIVATE"}`, "process_unverified"},
	} {
		data := fmt.Sprintf(`{"result":"%s","healthz":{"ok":%t,"url":"SYNTHETIC_PRIVATE"},"readyz":{"ok":%t,"body":"SYNTHETIC_PRIVATE"}%s}`, tc.result, tc.live, tc.ready, tc.extra)
		s := diagnoseFixture(t, "health", data)
		require.Equal(t, tc.want, s.Status)
		require.Equal(t, tc.live, *s.Live)
		require.Equal(t, tc.ready, *s.Ready)
	}
}

func TestDiagnoseRequest(t *testing.T) {
	data := `{"time":"2024-01-01T08:00:00+08:00","level":"WARN","request_id":"demo-request-17","msg":"SYNTHETIC_PRIVATE","rpc_request_id":"SYNTHETIC_PRIVATE","cmd_request_id":"SYNTHETIC_PRIVATE"}`
	s := diagnoseFixture(t, "request", data+strings.Repeat(" ", diagnosticLimit-len(data)))
	require.Equal(t, "attention", s.Status)
	require.Equal(t, "2024-01-01T00:00:00Z", s.At)
	require.Equal(t, "c0f2e0decb958972f55d38a9", s.RequestRef)
	t.Log("Synthetic requestRef", s.RequestRef)
	other := diagnoseFixture(t, "request", strings.Replace(data, "demo-request-17", "other", 1))
	require.NotEqual(t, s.RequestRef, other.RequestRef)
}

func TestDiagnoseInvalid(t *testing.T) {
	for _, tc := range [][2]string{
		{"health", `{"result":"fail"}`},
		{"health", `{"result":"ok","healthz":{"ok":true},"readyz":{"ok":false}}`},
		{"doctor", `{"result":"ok","checks":[{"id":"profile_load","status":"FAIL"}]}`},
		{"doctor", `{"result":"ok","checks":[` + strings.Repeat(`{"status":"PASS"},`, 128) + `{"status":"PASS"}]}`},
		{"request", `{"time":"SYNTHETIC_PRIVATE","level":"ERROR","request_id":"demo-request-17"}`},
		{"request", `{"time":"2024-01-01T00:00:00Z","level":"ERROR","request_id":"` + strings.Repeat("a", 129) + `"}`},
		{"request", "SYNTHETIC_PRIVATE"},
		{"request", strings.Repeat(" ", diagnosticLimit+1)},
		{"SYNTHETIC_PRIVATE", "{}"},
	} {
		out, stderr, err := executeCommandWithInput(t, map[string]string{"HOME": t.TempDir()}, tc[1], "diagnose", tc[0])
		require.ErrorIs(t, err, invalidDiagnostic)
		require.Empty(t, out+stderr)
		require.NotContains(t, err.Error(), "SYNTHETIC_PRIVATE")
	}
}
