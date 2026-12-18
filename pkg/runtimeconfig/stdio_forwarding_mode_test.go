package runtimeconfig

import (
	"strings"
	"testing"
)

func TestStdioForwardingModePrecedenceAcrossFlavors(t *testing.T) {
	t.Parallel()

	for _, flavor := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		for _, tc := range []struct {
			name, yaml, flag string
			env              *string
			want             string
		}{
			{name: "default", want: "serialized"},
			{name: "yaml-multiplexed", yaml: "multiplexed", want: "multiplexed"},
			{name: "yaml-serialized", yaml: "serialized", want: "serialized"},
			{name: "environment-multiplexed", yaml: "serialized", env: stdioModeEnvValue("multiplexed"), want: "multiplexed"},
			{name: "environment-serialized", yaml: "multiplexed", env: stdioModeEnvValue("serialized"), want: "serialized"},
			{name: "environment-empty", yaml: "multiplexed", env: stdioModeEnvValue(""), want: "serialized"},
			{name: "flag-multiplexed", yaml: "serialized", env: stdioModeEnvValue("serialized"), flag: "multiplexed", want: "multiplexed"},
			{name: "flag-serialized", yaml: "multiplexed", env: stdioModeEnvValue("multiplexed"), flag: "serialized", want: "serialized"},
		} {
			t.Run(string(flavor)+"/"+tc.name, func(t *testing.T) {
				t.Parallel()
				var args []string
				if tc.yaml != "" {
					args = append(args, "--config", writeRuntimeConfig(t, "mcp:\n  stdio_forwarding_mode: "+tc.yaml+"\n"))
				}
				if tc.flag != "" {
					args = append(args, "--mcp.stdio-forwarding-mode="+tc.flag)
				}
				env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": testAPIKey, "MCP_COMMAND": "echo"}
				if tc.env != nil {
					env["MCP_STDIO_FORWARDING_MODE"] = *tc.env
				}
				cfg, err := Load(args, flavor, lookupEnvMap(env))
				if err != nil {
					t.Fatal(err)
				}
				if cfg.MCP.StdioForwardingMode != tc.want {
					t.Fatalf("StdioForwardingMode = %q, want %q", cfg.MCP.StdioForwardingMode, tc.want)
				}
			})
		}
	}
}

func TestStdioForwardingModeRejectsInvalidValueUnlessOverridden(t *testing.T) {
	t.Parallel()

	for _, flavor := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		t.Run(string(flavor), func(t *testing.T) {
			t.Parallel()
			env := map[string]string{
				"CONTROL_PLANE_TUNNEL_ID":   testTunnelID,
				"CONTROL_PLANE_API_KEY":     testAPIKey,
				"MCP_COMMAND":               "echo",
				"MCP_STDIO_FORWARDING_MODE": "unknown",
			}
			if _, err := Load(nil, flavor, lookupEnvMap(env)); err == nil || !strings.Contains(err.Error(), "MCP_STDIO_FORWARDING_MODE") {
				t.Fatalf("expected invalid environment policy error, got %v", err)
			}
			cfg, err := Load([]string{"--mcp.stdio-forwarding-mode=serialized"}, flavor, lookupEnvMap(env))
			if err != nil {
				t.Fatal(err)
			}
			if cfg.MCP.StdioForwardingMode != "serialized" {
				t.Fatalf("StdioForwardingMode = %q, want serialized", cfg.MCP.StdioForwardingMode)
			}
			if _, err := Load([]string{"--mcp.stdio-forwarding-mode=unknown"}, flavor, lookupEnvMap(env)); err == nil || !strings.Contains(err.Error(), "--mcp.stdio-forwarding-mode") {
				t.Fatalf("expected invalid flag policy error, got %v", err)
			}

			delete(env, "MCP_STDIO_FORWARDING_MODE")
			args := []string{"--config", writeRuntimeConfig(t, "mcp:\n  stdio_forwarding_mode: unknown\n")}
			if _, err := Load(args, flavor, lookupEnvMap(env)); err == nil || !strings.Contains(err.Error(), "MCP_STDIO_FORWARDING_MODE") {
				t.Fatalf("expected invalid YAML policy error, got %v", err)
			}
			args = append(args, "--mcp.stdio-forwarding-mode=multiplexed")
			cfg, err = Load(args, flavor, lookupEnvMap(env))
			if err != nil {
				t.Fatal(err)
			}
			if cfg.MCP.StdioForwardingMode != "multiplexed" {
				t.Fatalf("StdioForwardingMode = %q, want multiplexed", cfg.MCP.StdioForwardingMode)
			}
		})
	}
}

func stdioModeEnvValue(value string) *string { return &value }
