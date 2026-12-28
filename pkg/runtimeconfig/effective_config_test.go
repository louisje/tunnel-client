package runtimeconfig

import (
	"crypto/tls"
	"fmt"
	"path/filepath"
	"strings"
	"testing"
)

func TestEffectiveConfigRecord(t *testing.T) {
	for _, f := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		for _, tc := range []struct{ name, yaml, env, cli, want, source string }{{"default", "", "", "", "serialized", "default"}, {"yaml", "multiplexed", "", "", "multiplexed", "yaml"}, {"env", "serialized", "multiplexed", "", "multiplexed", "environment"}, {"cli", "multiplexed", "multiplexed", "serialized", "serialized", "cli"}} {
			t.Run(string(f)+"/"+tc.name, func(t *testing.T) {
				env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": testAPIKey, "MCP_COMMAND": "echo secret-marker"}
				var args []string
				if tc.yaml != "" {
					args = append(args, "--config", writeRuntimeConfig(t, "mcp:\n  stdio_forwarding_mode: "+tc.yaml+"\n"))
				}
				if tc.env != "" {
					env["MCP_STDIO_FORWARDING_MODE"] = tc.env
				}
				if tc.cli != "" {
					args = append(args, "--mcp.stdio-forwarding-mode="+tc.cli)
				}
				c, e := Load(args, f, lookupEnvMap(env))
				if e != nil {
					t.Fatal(e)
				}
				r := c.Runtime.EffectiveConfig
				if r.Mode != tc.want || r.ModeSource != tc.source {
					t.Fatalf("record %+v", r)
				}
				b, e := r.Canonical()
				if e != nil || strings.Contains(string(b), "secret-marker") || strings.Contains(string(b), testAPIKey) {
					t.Fatal("canonical or redaction failed")
				}
				h, e := r.SHA256()
				h2, _ := r.SHA256()
				if e != nil || len(h) != 64 || h != h2 {
					t.Fatal("digest")
				}
				r.Mode = "invalid"
				if _, e = r.Canonical(); e == nil {
					t.Fatal("invalid accepted")
				}
			})
		}
	}
}

func TestEffectiveConfigSources(t *testing.T) {
	for _, profile := range []bool{false, true} {
		source := ""
		lookup := trackedFileLookup(lookupEnvMap(map[string]string{"K": "ambient"}), &fileConfigValues{ProfileFile: profile, Env: map[string]string{"K": "file"}}, func(k, v, s string) { source = s })
		v, _ := lookup("K")
		if profile {
			if v != "file" || source != "profile" {
				t.Fatal(v, source)
			}
		} else if v != "ambient" || source != "environment" {
			t.Fatal(v, source)
		}
	}
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": testAPIKey, "MCP_COMMAND": "echo", "MCP_STDIO_FORWARDING_MODE": "", "MCP_MAX_CONCURRENT_REQUESTS": "3", "MCP_STDIO_SEND_INITIALIZED_NOTIFICATION": "true"}
	c, e := Load([]string{"--config", writeRuntimeConfig(t, "mcp:\n  stdio_forwarding_mode: multiplexed\n"), "--mcp.max-concurrent-requests=4"}, FlavorRuntime, lookupEnvMap(env))
	if e != nil {
		t.Fatal(e)
	}
	r := c.Runtime.EffectiveConfig
	if r.Mode != "serialized" || r.ModeSource != "default" || r.MaxConcurrentRequests != 4 || r.ConcurrencySource != "cli" || !r.SendInitialized || r.InitializationSource != "environment" {
		t.Fatalf("%+v", r)
	}
	h, _ := r.SHA256()
	r.MaxConcurrentRequests++
	h2, _ := r.SHA256()
	if h == h2 {
		t.Fatal("digest unchanged")
	}
	r.Mode = "multiplexed"
	if _, e = r.Canonical(); e == nil {
		t.Fatal("implicit opt-in")
	}
}

func TestEffectiveConfigAuthority(t *testing.T) {
	for _, f := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		for _, named := range []bool{false, true} {
			t.Run(fmt.Sprintf("%s/named=%v", f, named), func(t *testing.T) {
				path := writeRuntimeConfig(t, "config_version: 1\nmcp:\n  stdio_forwarding_mode: multiplexed\n  max_concurrent_requests: 4\n  stdio_send_initialized_notification: true\n")
				args := []string{"--profile-file", path}
				if named {
					args = []string{"--profile-dir", filepath.Dir(path), "--profile", "runtime"}
				}
				env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": testAPIKey, "MCP_COMMAND": "echo", "MCP_STDIO_FORWARDING_MODE": "serialized", "MCP_MAX_CONCURRENT_REQUESTS": "2", "MCP_STDIO_SEND_INITIALIZED_NOTIFICATION": "false"}
				c, err := Load(args, f, lookupEnvMap(env))
				if err != nil {
					t.Fatal(err)
				}
				r := c.Runtime.EffectiveConfig
				if r.Mode != "multiplexed" || r.ModeSource != "profile" || r.MaxConcurrentRequests != 4 || r.ConcurrencySource != "profile" || !r.SendInitialized || r.InitializationSource != "profile" {
					t.Fatalf("%+v", r)
				}
				if err = c.Runtime.ValidateEffectiveConfig(c.MCP, f); err != nil {
					t.Fatal(err)
				}
				raw, _ := r.Canonical()
				digest, _ := r.SHA256()
				if _, err = VerifyEffectiveConfig(raw, digest); err != nil {
					t.Fatal(err)
				}
				for _, bad := range [][]byte{append([]byte(" "), raw...), append(raw, '\n'), []byte(strings.Replace(string(raw), "\"schema\":1", "\"schema\":1,\"schema\":1", 1))} {
					if _, err = VerifyEffectiveConfig(bad, digest); err == nil {
						t.Fatal("noncanonical accepted")
					}
				}
				if _, err = VerifyEffectiveConfig(raw, strings.Repeat("0", 64)); err == nil {
					t.Fatal("bad digest accepted")
				}
				forged := c.Runtime
				forged.EffectiveConfig.ModeSource = "cli"
				if err = forged.ValidateEffectiveConfig(c.MCP, f); err == nil {
					t.Fatal("forged source accepted")
				}
				forged = c.Runtime
				forged.EffectiveConfig = EffectiveConfigRecord{}
				if err = forged.ValidateEffectiveConfig(c.MCP, f); err == nil {
					t.Fatal("record removal accepted")
				}
				m := c.MCP
				m.MaxConcurrentRequests++
				if err = c.Runtime.ValidateEffectiveConfig(m, f); err == nil {
					t.Fatal("consumer mutation accepted")
				}
				args = append(args, "--mcp.stdio-forwarding-mode=serialized", "--mcp.max-concurrent-requests=6", "--mcp.stdio-send-initialized-notification=false")
				c, err = Load(args, f, lookupEnvMap(env))
				if err != nil {
					t.Fatal(err)
				}
				r = c.Runtime.EffectiveConfig
				if r.Mode != "serialized" || r.ModeSource != "cli" || r.MaxConcurrentRequests != 6 || r.ConcurrencySource != "cli" || r.SendInitialized || r.InitializationSource != "cli" {
					t.Fatalf("%+v", r)
				}
			})
		}
	}
}

// TLS policy is part of the pinned consumer contract.
func TestEffectiveConfigTLSPolicy(t *testing.T) {
	for _, tc := range []struct {
		name                 string
		args                 []string
		env                  map[string]string
		min                  uint16
		source, global, warn string
	}{
		{name: "default"},
		{name: "global", args: []string{"--tls-min-version=1.2", "--tls-warn-below=1.3"}, min: tls.VersionTLS12, source: "cli", global: "cli", warn: "cli"},
		{name: "scoped", env: map[string]string{"MCP_TLS_MIN_VERSION": "1.3"}, min: tls.VersionTLS13, source: "environment"},
		{name: "profile", args: []string{"--profile-file", writeRuntimeConfig(t, "tls_min_version: '1.2'\nmcp:\n  tls_min_version: '1.3'\n")}, env: map[string]string{"MCP_TLS_MIN_VERSION": "1.2"}, min: tls.VersionTLS13, source: "profile", global: "profile"},
		{name: "flag over profile", args: []string{"--profile-file", writeRuntimeConfig(t, "mcp:\n  tls_min_version: '1.3'\n"), "--mcp.tls-min-version=1.2"}, min: tls.VersionTLS12, source: "cli"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": testAPIKey, "MCP_COMMAND": "echo"}
			for k, v := range tc.env {
				env[k] = v
			}
			c, err := Load(tc.args, FlavorRuntime, lookupEnvMap(env))
			if err != nil {
				t.Fatal(err)
			}
			r := c.Runtime.EffectiveConfig
			if r.TLSMinVersion != tc.min || r.TLSMinSource != tc.source || r.TLSGlobalSource != tc.global || r.TLSWarnSource != tc.warn {
				t.Fatalf("unexpected TLS evidence: %+v", r)
			}
			if err := c.Runtime.ValidateEffectiveConfig(c.MCP, FlavorRuntime); err != nil {
				t.Fatal(err)
			}
			changed := c.MCP
			changed.TLSPolicy.WarnBelow = tls.VersionTLS12
			if err := c.Runtime.ValidateEffectiveConfig(changed, FlavorRuntime); err == nil {
				t.Fatal("TLS policy mutation accepted")
			}
		})
	}
}
