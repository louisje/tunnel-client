package e2e_test

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"debug/buildinfo"
	"encoding/hex"
	"encoding/json"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/openai/tunnel-client/testsupport/testctx"
	"github.com/stretchr/testify/require"
)

// Exercise actual locally built runtime binaries and their diagnostic output.
// The build record and signer are local test fixtures, not release attestation.
func TestRuntimeArtifactEffectiveConfigBinding(t *testing.T) {
	for _, tc := range []struct {
		flavor       runtimeconfig.Flavor
		target, name string
	}{
		{runtimeconfig.FlavorFull, "./cmd/client", "tunnel-client"},
		{runtimeconfig.FlavorRuntime, "./cmd/client-runtime", "tunnel-client-runtime"},
		{runtimeconfig.FlavorRuntimeCloudflared, "./cmd/client-runtime-cloudflared", "tunnel-client-runtime-cloudflared"},
	} {
		t.Run(string(tc.flavor), func(t *testing.T) {
			binary := buildRuntimeArtifact(t, tc.target, tc.name, string(tc.flavor))
			info, err := buildinfo.ReadFile(binary)
			require.NoError(t, err)
			require.Equal(t, "github.com/openai/tunnel-client/"+strings.TrimPrefix(tc.target, "./"), info.Path)
			env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": runtimeArtifactTunnelID, "CONTROL_PLANE_API_KEY": "binding-e2e-secret", "MCP_COMMAND": "nonexistent-binding-probe hidden-argument", "MCP_STDIO_FORWARDING_MODE": "multiplexed"}
			cfg, err := runtimeconfig.Load(nil, tc.flavor, func(k string) (string, bool) { v, ok := env[k]; return v, ok })
			require.NoError(t, err)
			ctx, cancel := testctx.WithDeadline(t, 5*time.Second)
			defer cancel()
			cmd := exec.CommandContext(ctx, binary, "run", "--effective-config")
			cmd.Dir = t.TempDir()
			for k, v := range env {
				cmd.Env = append(cmd.Env, k+"="+v)
			}
			if root, ok := os.LookupEnv("SystemRoot"); ok {
				cmd.Env = append(cmd.Env, "SystemRoot="+root)
			}
			output, err := cmd.Output()
			require.NoError(t, err)
			expected, err := cfg.Runtime.EffectiveConfigEvidence(cfg.MCP, tc.flavor)
			require.NoError(t, err)
			require.Equal(t, append(expected, '\n'), output)
			configDigest, err := cfg.Runtime.EffectiveConfig.SHA256()
			require.NoError(t, err)
			artifact, err := os.ReadFile(binary)
			require.NoError(t, err)
			hash := func(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
			build, err := json.Marshal(map[string]any{"schemaVersion": 1, "flavor": tc.flavor, "target": tc.target, "sourceSHA256": hash([]byte("local fixture, not verified source inventory"))})
			require.NoError(t, err)
			e := runtimeconfig.EvidenceExpectation{Flavor: tc.flavor, ConfigSHA256: configDigest, BuildSHA256: hash(build), ArtifactSHA256: hash(artifact), Challenge: hash([]byte("fixture challenge " + string(tc.flavor)))}
			key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{7}, ed25519.SeedSize))
			raw, err := cfg.Runtime.SignEffectiveConfigBinding(cfg.MCP, e, build, bytes.NewReader(artifact), key)
			require.NoError(t, err)
			v, err := runtimeconfig.NewEvidenceBindingVerifier(e, key.Public().(ed25519.PublicKey))
			require.NoError(t, err)
			actual, err := v.Verify(raw, build, bytes.NewReader(artifact))
			require.NoError(t, err)
			require.Equal(t, cfg.Runtime.EffectiveConfig, actual)
			_, err = v.Verify(raw, build, bytes.NewReader(artifact))
			require.Error(t, err)
		})
	}
}
