package adminui

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/openai/tunnel-client/pkg/codexappserver"
	"github.com/stretchr/testify/require"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	assistantkb "github.com/openai/tunnel-client/docs"
)

func TestCodexSandboxTypeNormalizesLegacyAliases(t *testing.T) {
	t.Parallel()

	cases := map[string]string{
		"":                   "workspace-write",
		"dangerFullAccess":   "danger-full-access",
		"workspaceWrite":     "workspace-write",
		"readOnly":           "read-only",
		"danger-full-access": "danger-full-access",
	}

	for input, want := range cases {
		if got := codexSandboxType(input); got != want {
			t.Fatalf("codexSandboxType(%q) = %q, want %q", input, got, want)
		}
	}
}

func TestBuildTextInputItemUsesDirectTextVariant(t *testing.T) {
	t.Parallel()

	item := buildTextInputItem("diagnose tunnel state")
	if got := item["type"]; got != "text" {
		t.Fatalf("type = %#v, want %q", got, "text")
	}
	if got := item["text"]; got != "diagnose tunnel state" {
		t.Fatalf("text = %#v, want %q", got, "diagnose tunnel state")
	}
	if _, ok := item["content"]; ok {
		t.Fatalf("content should be omitted for text variant")
	}
}

func TestBuildCodexKnowledgeItemUsesPackagedDocs(t *testing.T) {
	t.Parallel()

	item := buildCodexKnowledgeItem("How do I connect this tunnel to ChatGPT?")
	if item == nil {
		t.Fatal("expected knowledge item")
	}
	content, ok := item["content"].([]map[string]any)
	if !ok || len(content) == 0 {
		t.Fatalf("unexpected content payload: %#v", item["content"])
	}
	text, _ := content[0]["text"].(string)
	if text == "" {
		t.Fatalf("expected knowledge text, got %#v", content[0]["text"])
	}
	for _, snippet := range []string{
		"Packaged tunnel-client knowledge base injected from the binary.",
		"docs/end-user-guide.md",
		"docs/onboarding.md",
		"Connect ChatGPT",
		"Connection: Tunnel",
		"paste the `tunnel_id`",
	} {
		if !strings.Contains(text, snippet) {
			t.Fatalf("expected knowledge text to contain %q, got:\n%s", snippet, text)
		}
	}
}

func TestBuildCodexKnowledgeItemUsesBundledPluginReferences(t *testing.T) {
	t.Parallel()

	item := buildCodexKnowledgeItem("How do I install the codex plugin from the tunnel-client binary?")
	if item == nil {
		t.Fatal("expected knowledge item")
	}
	content, ok := item["content"].([]map[string]any)
	if !ok || len(content) == 0 {
		t.Fatalf("unexpected content payload: %#v", item["content"])
	}
	text, _ := content[0]["text"].(string)
	if text == "" {
		t.Fatalf("expected knowledge text, got %#v", content[0]["text"])
	}
	for _, snippet := range []string{
		"Curated tunnel-mcp plugin references injected from the binary.",
		"plugins/tunnel-mcp/skills/tunnel-mcp/references/setup-and-install.md",
		"tunnel-client codex plugin install",
	} {
		if !strings.Contains(text, snippet) {
			t.Fatalf("expected knowledge text to contain %q, got:\n%s", snippet, text)
		}
	}
}

func TestBuildCodexKnowledgeItemUsesBundledBinaryGuidance(t *testing.T) {
	t.Parallel()

	item := buildCodexKnowledgeItem("The plugin is installed but tunnel-client is missing. How do I install the binary?")
	if item == nil {
		t.Fatal("expected knowledge item")
	}
	content, ok := item["content"].([]map[string]any)
	if !ok || len(content) == 0 {
		t.Fatalf("unexpected content payload: %#v", item["content"])
	}
	text, _ := content[0]["text"].(string)
	if text == "" {
		t.Fatalf("expected knowledge text, got %#v", content[0]["text"])
	}
	_, _, binaryFlag := assistantkb.BinaryAcquisitionGuidanceForOS(runtime.GOOS)
	for _, snippet := range []string{
		"Deterministic tunnel-client binary-missing guidance injected from the binary.",
		"Curated tunnel-mcp plugin references injected from the binary.",
		"plugins/tunnel-mcp/skills/tunnel-mcp/references/binary.md",
		"https://github.com/openai/tunnel-client/releases/latest",
		"https://github.com/openai/tunnel-client",
		"git clone https://github.com/openai/tunnel-client.git",
		"TUNNEL_CLIENT_BIN",
		binaryFlag,
	} {
		if !strings.Contains(text, snippet) {
			t.Fatalf("expected knowledge text to contain %q, got:\n%s", snippet, text)
		}
	}
	for _, bad := range []string{
		"python3 scripts/install_plugin.py",
		"python3 plugins/tunnel-mcp/scripts/install_plugin.py",
	} {
		if strings.Contains(text, bad) {
			t.Fatalf("expected knowledge text to omit %q, got:\n%s", bad, text)
		}
	}
}

func TestCodexStatusDuringGatedStartup(t *testing.T) {
	entered, release := make(chan struct{}), make(chan struct{})
	var once sync.Once
	unblock := func() { once.Do(func() { close(release) }) }
	defer unblock()
	b := codexappserver.NewBridgeWithStarter(nil, nil, func(string) (string, bool) { return "", false }, func(*exec.Cmd) error { close(entered); <-release; return errors.New("injected start failure") })
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	started := make(chan error, 1)
	go func() { started <- b.EnsureStarted(ctx) }()
	t.Cleanup(func() {
		unblock()
		c, stop := context.WithTimeout(context.Background(), 2*time.Second)
		defer stop()
		_ = b.Stop(c)
	})
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("startup gate not entered")
	}
	handler := handleCodexStatus(routeParams{CodexBridge: b})
	for _, path := range []string{"/api/codex/status", "/tools/tunnel/api/codex/status"} {
		mux := http.NewServeMux()
		mux.HandleFunc("/api/codex/status", handler)
		var h http.Handler = mux
		if strings.HasPrefix(path, "/tools/tunnel/") {
			h = http.StripPrefix("/tools/tunnel", mux)
		}
		done := make(chan *httptest.ResponseRecorder, 1)
		go func() {
			r := httptest.NewRecorder()
			h.ServeHTTP(r, httptest.NewRequest(http.MethodGet, path, nil))
			done <- r
		}()
		select {
		case r := <-done:
			require.Equal(t, http.StatusOK, r.Code)
			var response codexStatusResponse
			require.NoError(t, json.Unmarshal(r.Body.Bytes(), &response))
			require.Equal(t, "starting", response.State)
			require.True(t, response.Starting)
			require.False(t, response.Ready)
		case <-ctx.Done():
			t.Fatal("HTTP status blocked on startup")
		}
	}
	stopCtx, stopCancel := context.WithCancel(ctx)
	stopCancel()
	require.ErrorIs(t, b.Stop(stopCtx), context.Canceled)
	unblock()
	require.NoError(t, b.Stop(ctx))
	select {
	case err := <-started:
		require.Error(t, err)
	case <-ctx.Done():
		t.Fatal("startup not joined")
	}
}
