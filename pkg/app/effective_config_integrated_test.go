package app

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/openai/tunnel-client/pkg/config"
	"github.com/openai/tunnel-client/pkg/runtimeapp"
	cloudflaredapp "github.com/openai/tunnel-client/pkg/runtimeapp/cloudflared"
	"github.com/openai/tunnel-client/pkg/runtimecli"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/spf13/pflag"
	"github.com/stretchr/testify/require"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.uber.org/fx"
)

func integratedEvidenceHash(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// TestEffectiveConfigIntegratedAuthorityChain runs the real loader, real Fx
// consumer assembly (without Start), canonical CLI writer, trusted collector
// and external verifier. Build records and binary bytes here are deterministic
// fixtures; actual executable smoke coverage lives in e2e.
func TestEffectiveConfigIntegratedAuthorityChain(t *testing.T) {
	type contextFixture struct {
		name                  string
		expected              runtimeconfig.EvidenceExpectation
		build, binary, signed []byte
		record                runtimeconfig.EffectiveConfigRecord
	}
	var fixtures []contextFixture
	dir := t.TempDir()
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{19}, ed25519.SeedSize))
	pub := key.Public().(ed25519.PublicKey)
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": "tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "CONTROL_PLANE_API_KEY": "integrated-secret", "MCP_COMMAND": "nonexistent-integrated-probe secret-argument", "MCP_STDIO_FORWARDING_MODE": "serialized", "MCP_MAX_CONCURRENT_REQUESTS": "2", "MCP_STDIO_SEND_INITIALIZED_NOTIFICATION": "false"}
	lookup := func(k string) (string, bool) { v, ok := env[k]; return v, ok }
	profiles := []struct {
		name, mode  string
		limit       int
		initialized bool
		named       bool
	}{
		{"experimental", "multiplexed", 4, true, true},
		{"serialized", "serialized", 7, false, false},
	}
	for _, p := range profiles {
		raw := fmt.Sprintf("config_version: 1\nmcp:\n  stdio_forwarding_mode: %s\n  max_concurrent_requests: %d\n  stdio_send_initialized_notification: %t\n", p.mode, p.limit, p.initialized)
		require.NoError(t, os.WriteFile(filepath.Join(dir, p.name+".yaml"), []byte(raw), 0600))
	}
	for _, f := range []runtimeconfig.Flavor{runtimeconfig.FlavorFull, runtimeconfig.FlavorRuntime, runtimeconfig.FlavorRuntimeCloudflared} {
		for _, p := range profiles {
			t.Run(string(f)+"/"+p.name, func(t *testing.T) {
				args := []string{"--profile-file", filepath.Join(dir, p.name+".yaml")}
				if p.named {
					args = []string{"--profile-dir", dir, "--profile", p.name}
				}
				// Profile wins over environment; CLI overrides concurrency on the second case.
				want := runtimeconfig.EffectiveConfigRecord{Schema: 1, Flavor: f, Mode: p.mode, ModeSource: "profile", MaxConcurrentRequests: p.limit, ConcurrencySource: "profile", SendInitialized: p.initialized, InitializationSource: "profile"}
				if !p.named {
					args = append(args, "--mcp.max-concurrent-requests=8")
					want.MaxConcurrentRequests = 8
					want.ConcurrencySource = "cli"
				}
				provider := sdkmetric.NewMeterProvider()
				t.Cleanup(func() { _ = provider.Shutdown(context.Background()) })
				var actual *runtimeconfig.MCPConfig
				opts := []fx.Option{fx.NopLogger, fx.Replace(provider), fx.Provide(func() io.Writer { return io.Discard }), fx.Populate(&actual)}
				var rt runtimeconfig.RuntimeConfig
				var original runtimeconfig.MCPConfig
				var graph *fx.App
				switch f {
				case runtimeconfig.FlavorFull:
					c, err := config.Load(args, lookup)
					require.NoError(t, err)
					rt, original = c.Runtime, c.MCP
					graph = NewWithRuntime(c, RuntimeOptions{DisableHealthAdmin: true}, opts...)
				case runtimeconfig.FlavorRuntime:
					c, err := runtimeconfig.Load(args, f, lookup)
					require.NoError(t, err)
					rt, original = c.Runtime, c.MCP
					graph = runtimeapp.New(c, opts...)
				case runtimeconfig.FlavorRuntimeCloudflared:
					fs := pflag.NewFlagSet("fixture", pflag.ContinueOnError)
					runtimeconfig.RegisterFlags(fs, f)
					require.NoError(t, fs.Parse(args))
					c, err := runtimeconfig.LoadCloudflaredFromFlagSet(fs, lookup)
					require.NoError(t, err)
					rt, original = c.Runtime.Runtime, c.Runtime.MCP
					graph = cloudflaredapp.New(c, opts...)
				}
				require.NoError(t, graph.Err())
				require.NotNil(t, actual)
				require.Equal(t, want, rt.EffectiveConfig)
				require.Equal(t, want.Mode, actual.StdioForwardingMode)
				require.Equal(t, want.MaxConcurrentRequests, actual.MaxConcurrentRequests)
				require.Equal(t, want.SendInitialized, actual.StdioSendInitializedNotification)
				require.NoError(t, rt.ValidateEffectiveConfig(*actual, f))
				expectedDigest, err := want.SHA256()
				require.NoError(t, err)
				var output bytes.Buffer
				require.NoError(t, runtimecli.WriteEffectiveConfig(&output, rt, *actual, f))
				var envelope struct {
					Record json.RawMessage
					SHA256 string
				}
				require.NoError(t, json.Unmarshal(output.Bytes(), &envelope))
				require.Equal(t, expectedDigest, envelope.SHA256)
				verified, err := runtimeconfig.VerifyEffectiveConfig(envelope.Record, expectedDigest)
				require.NoError(t, err)
				require.Equal(t, want, verified)
				for _, secret := range []string{"integrated-secret", "secret-argument", env["CONTROL_PLANE_TUNNEL_ID"], dir} {
					require.NotContains(t, output.String(), secret)
				}
				target := map[runtimeconfig.Flavor]string{runtimeconfig.FlavorFull: "./cmd/client", runtimeconfig.FlavorRuntime: "./cmd/client-runtime", runtimeconfig.FlavorRuntimeCloudflared: "./cmd/client-runtime-cloudflared"}[f]
				for artifact := 0; artifact < 2; artifact++ {
					binary := []byte(fmt.Sprintf("fixture binary %s rebuild %d", f, artifact))
					build, err := json.Marshal(map[string]any{"schemaVersion": 1, "flavor": f, "target": target, "sourceSHA256": integratedEvidenceHash([]byte(fmt.Sprintf("fixture source %d", artifact)))})
					require.NoError(t, err)
					// Reuse the two synthetic challenge values across fixture rows only
					// to isolate profile and artifact mismatches from challenge mismatch.
					for challenge := 0; challenge < 2; challenge++ {
						name := fmt.Sprintf("%s/%s/artifact%d/challenge%d", f, p.name, artifact, challenge)
						e := runtimeconfig.EvidenceExpectation{Flavor: f, ConfigSHA256: expectedDigest, BuildSHA256: integratedEvidenceHash(build), ArtifactSHA256: integratedEvidenceHash(binary), Challenge: integratedEvidenceHash([]byte(fmt.Sprintf("fixture challenge %d", challenge)))}
						signed, err := rt.SignEffectiveConfigBinding(*actual, e, build, bytes.NewReader(binary), key)
						require.NoError(t, err)
						for _, secret := range []string{"integrated-secret", "secret-argument", env["CONTROL_PLANE_TUNNEL_ID"], dir} {
							require.NotContains(t, string(signed), secret)
						}
						var signedEnvelope struct{ Record json.RawMessage }
						require.NoError(t, json.Unmarshal(signed, &signedEnvelope))
						var signedRecord struct {
							Config       json.RawMessage
							ConfigSHA256 string `json:"config_sha256"`
						}
						require.NoError(t, json.Unmarshal(signedEnvelope.Record, &signedRecord))
						require.Equal(t, envelope.Record, signedRecord.Config)
						require.Equal(t, expectedDigest, signedRecord.ConfigSHA256)
						fixtures = append(fixtures, contextFixture{name, e, build, binary, signed, want})
						drift := *actual
						drift.MaxConcurrentRequests++
						b, err := rt.SignEffectiveConfigBinding(drift, e, build, bytes.NewReader(binary), key)
						require.Error(t, err)
						require.Empty(t, b)
						forged := rt
						forged.EffectiveConfig.ModeSource = "cli"
						b, err = forged.SignEffectiveConfigBinding(original, e, build, bytes.NewReader(binary), key)
						require.Error(t, err)
						require.Empty(t, b)
					}
				}
			})
		}
	}
	require.Len(t, fixtures, 24)
	for i, expected := range fixtures {
		t.Run("verify/"+expected.name, func(t *testing.T) {
			v, err := runtimeconfig.NewEvidenceBindingVerifier(expected.expected, pub)
			require.NoError(t, err)
			for j, offered := range fixtures {
				if i == j {
					continue
				}
				// The offered signed evidence is internally valid, and accompanied by
				// its own build and binary. Only independently pinned expectations
				// can distinguish it from the intended exchange.
				got, err := v.Verify(offered.signed, offered.build, bytes.NewReader(offered.binary))
				require.Error(t, err, "accepted %s for %s", offered.name, expected.name)
				require.Equal(t, runtimeconfig.EffectiveConfigRecord{}, got)
			}
			got, err := v.Verify(expected.signed, expected.build, bytes.NewReader(expected.binary))
			require.NoError(t, err)
			require.Equal(t, expected.record, got)
			_, err = v.Verify(expected.signed, expected.build, bytes.NewReader(expected.binary))
			require.Error(t, err)
		})
	}
	// A profile name/path is intentionally not an allowlisted identity. Equal
	// effective values and winning source labels have equal canonical digests.
	alias := filepath.Join(dir, "alias.yaml")
	raw, err := os.ReadFile(filepath.Join(dir, "experimental.yaml"))
	require.NoError(t, err)
	require.NoError(t, os.WriteFile(alias, raw, 0600))
	a, err := runtimeconfig.Load([]string{"--profile-file", alias}, runtimeconfig.FlavorRuntime, lookup)
	require.NoError(t, err)
	b, err := runtimeconfig.Load([]string{"--profile", "experimental", "--profile-dir", dir}, runtimeconfig.FlavorRuntime, lookup)
	require.NoError(t, err)
	require.Equal(t, a.Runtime.EffectiveConfig, b.Runtime.EffectiveConfig)
	ha, err := a.Runtime.EffectiveConfig.SHA256()
	require.NoError(t, err)
	hb, err := b.Runtime.EffectiveConfig.SHA256()
	require.NoError(t, err)
	require.Equal(t, ha, hb)
}
