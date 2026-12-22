package runtimeconfig

import (
	"bytes"
	"encoding/json"
	"testing"
)

func TestEffectiveConfigEvidenceExport(t *testing.T) {
	for _, f := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		t.Run(string(f), func(t *testing.T) {
			env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": "synthetic-secret-key", "MCP_COMMAND": "echo hidden-command"}
			c, err := Load(nil, f, lookupEnvMap(env))
			if err != nil {
				t.Fatal(err)
			}
			raw, err := c.Runtime.EffectiveConfigEvidence(c.MCP, f)
			if err != nil {
				t.Fatal(err)
			}
			second, err := c.Runtime.EffectiveConfigEvidence(c.MCP, f)
			if err != nil || !bytes.Equal(raw, second) {
				t.Fatal("unstable evidence")
			}
			for _, secret := range []string{"synthetic-secret-key", "hidden-command", testTunnelID} {
				if bytes.Contains(raw, []byte(secret)) {
					t.Fatal("secret exposed")
				}
			}
			var envelope struct {
				Record json.RawMessage
				SHA256 string
			}
			if err = json.Unmarshal(raw, &envelope); err != nil {
				t.Fatal(err)
			}
			record, err := VerifyEffectiveConfig(envelope.Record, envelope.SHA256)
			if err != nil || record != c.Runtime.EffectiveConfig {
				t.Fatal("verification failed", err)
			}
			for name, alter := range map[string]func(*Config){"source": func(c *Config) { c.Runtime.EffectiveConfig.ModeSource = "cli" }, "consumer": func(c *Config) { c.MCP.MaxConcurrentRequests++ }, "pin": func(c *Config) { c.Runtime.effectiveConfigDigest = "invalid" }, "unprovenanced": func(c *Config) { c.Runtime = RuntimeConfig{} }} {
				t.Run(name, func(t *testing.T) {
					copy := *c
					alter(&copy)
					if b, err := copy.Runtime.EffectiveConfigEvidence(copy.MCP, f); err == nil || b != nil {
						t.Fatal("invalid evidence exported")
					}
				})
			}
			other := FlavorFull
			if f == other {
				other = FlavorRuntime
			}
			if b, err := c.Runtime.EffectiveConfigEvidence(c.MCP, other); err == nil || b != nil {
				t.Fatal("cross flavor evidence exported")
			}
		})
	}
}
