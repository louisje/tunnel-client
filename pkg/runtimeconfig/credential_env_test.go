package runtimeconfig

import (
	"os"
	"path/filepath"
	"testing"
)

func TestControlPlaneAPIKeyResolverTracksConsumedEnvironmentName(t *testing.T) {
	t.Parallel()

	lookup := func(values map[string]string) func(string) (string, bool) {
		return func(name string) (string, bool) {
			value, ok := values[name]
			return value, ok
		}
	}

	file := filepath.Join(t.TempDir(), "fake-control-plane-key")
	if err := os.WriteFile(file, []byte("fake-file-key"), 0600); err != nil {
		t.Fatal(err)
	}

	tests := []struct {
		name       string
		flagValue  string
		env        map[string]string
		wantKey    string
		wantSource string
		wantError  bool
	}{
		{name: "explicit custom env source", flagValue: "env:CUSTOM_PARENT_KEY", env: map[string]string{"CUSTOM_PARENT_KEY": "fake-custom-key"}, wantKey: "fake-custom-key", wantSource: "CUSTOM_PARENT_KEY"},
		{name: "explicit env source empty", flagValue: "env:CUSTOM_PARENT_KEY", env: map[string]string{"CUSTOM_PARENT_KEY": ""}, wantSource: "CUSTOM_PARENT_KEY", wantError: true},
		{name: "explicit env source missing", flagValue: "env:CUSTOM_PARENT_KEY", env: map[string]string{}, wantSource: "CUSTOM_PARENT_KEY", wantError: true},
		{name: "file source is not an env source", flagValue: "file:" + file, env: map[string]string{"OPENAI_API_KEY": "fake-unconsumed"}, wantKey: "fake-file-key"},
		{name: "literal source rejected", flagValue: "not-a-reference", env: map[string]string{}, wantError: true},
		{name: "control plane env wins", env: map[string]string{"CONTROL_PLANE_API_KEY": "fake-cp-key", "OPENAI_API_KEY": "fake-openai-key"}, wantKey: "fake-cp-key", wantSource: "CONTROL_PLANE_API_KEY"},
		{name: "empty control plane env blocks fallback", env: map[string]string{"CONTROL_PLANE_API_KEY": "", "OPENAI_API_KEY": "fake-openai-key"}, wantSource: "CONTROL_PLANE_API_KEY", wantError: true},
		{name: "OpenAI env used only as fallback", env: map[string]string{"OPENAI_API_KEY": "fake-openai-key"}, wantKey: "fake-openai-key", wantSource: "OPENAI_API_KEY"},
		{name: "no env credential", env: map[string]string{}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			key, source, err := getControlPlaneAPIKey(tt.flagValue, lookup(tt.env))
			if (err != nil) != tt.wantError {
				t.Fatalf("getControlPlaneAPIKey() error = %v, wantError %v", err, tt.wantError)
			}
			if key != tt.wantKey || source != tt.wantSource {
				t.Fatalf("getControlPlaneAPIKey() = (key present %t, source %q), want (key present %t, source %q)",
					key != "", source, tt.wantKey != "", tt.wantSource)
			}
		})
	}
}

func TestLoadFromFlagSetTracksControlPlaneCredentialEnvironment(t *testing.T) {
	t.Parallel()

	file := filepath.Join(t.TempDir(), "fake-file-key")
	if err := os.WriteFile(file, []byte("fake-file-key"), 0600); err != nil {
		t.Fatal(err)
	}
	tests := []struct {
		name      string
		args      []string
		env       map[string]string
		wantNames []string
	}{
		{
			name:      "explicit custom environment source",
			args:      []string{"--control-plane.api-key", "env:CUSTOM_PARENT_KEY"},
			env:       map[string]string{"CUSTOM_PARENT_KEY": "fake-explicit-key"},
			wantNames: []string{"CUSTOM_PARENT_KEY"},
		},
		{
			name:      "control plane environment fallback",
			env:       map[string]string{"CONTROL_PLANE_API_KEY": "fake-cp-key", "OPENAI_API_KEY": "fake-openai-key"},
			wantNames: []string{"CONTROL_PLANE_API_KEY"},
		},
		{
			name:      "OpenAI environment fallback",
			env:       map[string]string{"OPENAI_API_KEY": "fake-openai-key"},
			wantNames: []string{"OPENAI_API_KEY"},
		},
		{
			name: "file source does not remove unrelated ambient OpenAI key",
			args: []string{"--control-plane.api-key", "file:" + file},
			env:  map[string]string{"OPENAI_API_KEY": "fake-unconsumed-openai-key"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			args := append([]string{"--control-plane.tunnel-id", testTunnelID, "--mcp.command", "fake-child"}, tt.args...)
			cfg, err := LoadFromFlagSet(runtimeFlagSet(t, FlavorRuntime, args...), lookupEnvMap(tt.env))
			if err != nil {
				t.Fatalf("LoadFromFlagSet failed for %s: %v", tt.name, err)
			}
			if len(cfg.MCP.StdioParentCredentialEnvNames) != len(tt.wantNames) {
				t.Fatalf("tracked environment-name count = %d, want %d", len(cfg.MCP.StdioParentCredentialEnvNames), len(tt.wantNames))
			}
			for i, want := range tt.wantNames {
				if got := cfg.MCP.StdioParentCredentialEnvNames[i]; got != want {
					t.Fatalf("tracked environment source = %q, want %q", got, want)
				}
			}
		})
	}
}
