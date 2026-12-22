package e2e_test

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/openai/tunnel-client/testsupport/testctx"
	"github.com/stretchr/testify/require"
)

// The local executable and CLI export are real. The build record, key, and
// independent expectations are test fixtures, not authenticated provenance.
func TestRuntimeArtifactProfileEvidenceMatrix(t *testing.T) {
	type fixture struct {
		name, path    string
		expected      runtimeconfig.EvidenceExpectation
		build, signed []byte
	}
	var all []fixture
	hash := func(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{23}, ed25519.SeedSize))
	pub := key.Public().(ed25519.PublicKey)
	dir := t.TempDir()
	profiles := []struct {
		name, mode string
		named      bool
	}{
		{"experimental", "multiplexed", true}, {"serialized", "serialized", false},
	}
	for _, p := range profiles {
		require.NoError(t, os.WriteFile(filepath.Join(dir, p.name+".yaml"), []byte("config_version: 1\nmcp:\n  stdio_forwarding_mode: "+p.mode+"\n  max_concurrent_requests: 4\n"), 0600))
	}
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": runtimeArtifactTunnelID, "CONTROL_PLANE_API_KEY": "matrix-secret", "MCP_COMMAND": "nonexistent-matrix-probe hidden-argument", "MCP_STDIO_FORWARDING_MODE": "serialized"}
	lookup := func(k string) (string, bool) { v, ok := env[k]; return v, ok }
	open := func(t *testing.T, path string) *os.File {
		t.Helper()
		f, err := os.Open(path)
		require.NoError(t, err)
		t.Cleanup(func() { _ = f.Close() })
		return f
	}
	for _, tc := range []struct {
		flavor       runtimeconfig.Flavor
		target, name string
	}{
		{runtimeconfig.FlavorFull, "./cmd/client", "tunnel-client"}, {runtimeconfig.FlavorRuntime, "./cmd/client-runtime", "tunnel-client-runtime"}, {runtimeconfig.FlavorRuntimeCloudflared, "./cmd/client-runtime-cloudflared", "tunnel-client-runtime-cloudflared"},
	} {
		binary := buildRuntimeArtifact(t, tc.target, tc.name, string(tc.flavor))
		h := sha256.New()
		f := open(t, binary)
		_, err := io.Copy(h, f)
		require.NoError(t, err)
		require.NoError(t, f.Close())
		artifactDigest := hex.EncodeToString(h.Sum(nil))
		build, err := json.Marshal(map[string]any{"schemaVersion": 1, "flavor": tc.flavor, "target": tc.target, "sourceSHA256": hash([]byte("synthetic local matrix source"))})
		require.NoError(t, err)
		for _, p := range profiles {
			t.Run(string(tc.flavor)+"/"+p.name, func(t *testing.T) {
				args := []string{"--profile-file", filepath.Join(dir, p.name+".yaml")}
				if p.named {
					args = []string{"--profile-dir", dir, "--profile", p.name}
				}
				cfg, err := runtimeconfig.Load(args, tc.flavor, lookup)
				require.NoError(t, err)
				require.Equal(t, p.mode, cfg.Runtime.EffectiveConfig.Mode)
				require.Equal(t, "profile", cfg.Runtime.EffectiveConfig.ModeSource)
				ctx, cancel := testctx.WithDeadline(t, 5*time.Second)
				defer cancel()
				cmd := exec.CommandContext(ctx, binary, append([]string{"run", "--effective-config"}, args...)...)
				cmd.Dir = dir
				for k, v := range env {
					cmd.Env = append(cmd.Env, k+"="+v)
				}
				if root, ok := os.LookupEnv("SystemRoot"); ok {
					cmd.Env = append(cmd.Env, "SystemRoot="+root)
				}
				output, err := cmd.Output()
				require.NoError(t, err)
				evidence, err := cfg.Runtime.EffectiveConfigEvidence(cfg.MCP, tc.flavor)
				require.NoError(t, err)
				require.Equal(t, append(evidence, '\n'), output)
				require.NotContains(t, string(output), "matrix-secret")
				require.NotContains(t, string(output), "hidden-argument")
				require.NotContains(t, string(output), dir)
				digest, err := cfg.Runtime.EffectiveConfig.SHA256()
				require.NoError(t, err)
				e := runtimeconfig.EvidenceExpectation{Flavor: tc.flavor, ConfigSHA256: digest, BuildSHA256: hash(build), ArtifactSHA256: artifactDigest, Challenge: hash([]byte("shared deterministic fixture challenge"))}
				input := open(t, binary)
				signed, err := cfg.Runtime.SignEffectiveConfigBinding(cfg.MCP, e, build, input, key)
				require.NoError(t, err)
				require.NoError(t, input.Close())
				all = append(all, fixture{string(tc.flavor) + "/" + p.name, binary, e, build, signed})
			})
		}
	}
	require.Len(t, all, 6)
	for i, want := range all {
		t.Run("verify/"+want.name, func(t *testing.T) {
			v, err := runtimeconfig.NewEvidenceBindingVerifier(want.expected, pub)
			require.NoError(t, err)
			for j, other := range all {
				if i == j {
					continue
				}
				r := open(t, other.path)
				_, err := v.Verify(other.signed, other.build, r)
				require.NoError(t, r.Close())
				require.Error(t, err)
				if want.path != other.path {
					// Keep the genuine signature, expected flavor and build record,
					// but supply real bytes of the wrong runtime executable.
					r = open(t, other.path)
					_, err = v.Verify(want.signed, want.build, r)
					require.NoError(t, r.Close())
					require.Error(t, err)
				}
			}
			r := open(t, want.path)
			got, err := v.Verify(want.signed, want.build, r)
			require.NoError(t, r.Close())
			require.NoError(t, err)
			require.True(t, strings.HasPrefix(want.name, string(got.Flavor)+"/"))
		})
	}
}
