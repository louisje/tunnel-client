package runtimeconfig

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"sync"
	"testing"
)

func bindingHash(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}
func bindingKey(b byte) ed25519.PrivateKey {
	return ed25519.NewKeyFromSeed(bytes.Repeat([]byte{b}, ed25519.SeedSize))
}

type failedArtifact struct{}

func (failedArtifact) Read([]byte) (int, error) { return 0, errors.New("secret path") }

func TestEffectiveConfigEvidenceBinding(t *testing.T) {
	for _, f := range []Flavor{FlavorFull, FlavorRuntime, FlavorRuntimeCloudflared} {
		t.Run(string(f), func(t *testing.T) {
			env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": testTunnelID, "CONTROL_PLANE_API_KEY": "synthetic-secret", "MCP_COMMAND": "echo hidden-command"}
			c, err := Load(nil, f, lookupEnvMap(env))
			if err != nil {
				t.Fatal(err)
			}
			target := map[Flavor]string{FlavorFull: "./cmd/client", FlavorRuntime: "./cmd/client-runtime", FlavorRuntimeCloudflared: "./cmd/client-runtime-cloudflared"}[f]
			// Same schema and target naming as scripts/build_provenance.py;
			// synthetic independently pinned record, not an attested build.
			build := []byte(fmt.Sprintf("{\"flavor\":%q,\"schemaVersion\":1,\"sourceSHA256\":%q,\"target\":%q}\n", f, strings.Repeat("a", 64), target))
			binary := []byte("synthetic binary for " + string(f))
			e := EvidenceExpectation{f, c.Runtime.effectiveConfigDigest, bindingHash(build), bindingHash(binary), strings.Repeat("b", 64)}
			key := bindingKey(1)
			pub := key.Public().(ed25519.PublicKey)
			sign := func(conf *Config, e EvidenceExpectation, b []byte, r io.Reader, k ed25519.PrivateKey) ([]byte, error) {
				return conf.Runtime.SignEffectiveConfigBinding(conf.MCP, e, b, r, k)
			}
			raw, err := sign(c, e, build, bytes.NewReader(binary), key)
			if err != nil {
				t.Fatal(err)
			}
			second, err := sign(c, e, build, bytes.NewReader(binary), key)
			if err != nil || !bytes.Equal(raw, second) {
				t.Fatal("non-deterministic binding", err)
			}
			for _, secret := range []string{"synthetic-secret", "hidden-command", testTunnelID} {
				if bytes.Contains(raw, []byte(secret)) {
					t.Fatal("secret exposed")
				}
			}
			newVerifier := func(e EvidenceExpectation, k ed25519.PublicKey) *EvidenceBindingVerifier {
				v, err := NewEvidenceBindingVerifier(e, k)
				if err != nil {
					t.Fatal(err)
				}
				return v
			}
			v := newVerifier(e, pub)
			if _, err := v.Verify(raw, build, failedArtifact{}); err == nil || strings.Contains(err.Error(), "secret") {
				t.Fatal("reader failure", err)
			}
			if record, err := v.Verify(raw, build, bytes.NewReader(binary)); err != nil || record != c.Runtime.EffectiveConfig {
				t.Fatal("valid binding", err)
			}
			if _, err := v.Verify(raw, build, bytes.NewReader(binary)); err == nil {
				t.Fatal("same challenge replay accepted")
			}
			// A fresh verifier must reject a previously valid signature for an old challenge.
			fresh := e
			fresh.Challenge = strings.Repeat("c", 64)
			otherFlavor := e
			otherFlavor.Flavor = FlavorFull
			if f == FlavorFull {
				otherFlavor.Flavor = FlavorRuntime
			}
			otherConfig := e
			otherConfig.ConfigSHA256 = strings.Repeat("d", 64)
			otherBuild := e
			otherBuild.BuildSHA256 = strings.Repeat("e", 64)
			otherArtifact := e
			otherArtifact.ArtifactSHA256 = strings.Repeat("f", 64)
			for _, tc := range []struct {
				name string
				e    EvidenceExpectation
				key  ed25519.PublicKey
			}{
				{"old challenge", fresh, pub}, {"wrong flavor", otherFlavor, pub}, {"wrong config pin", otherConfig, pub}, {"wrong build pin", otherBuild, pub}, {"wrong artifact pin", otherArtifact, pub}, {"untrusted signer", e, bindingKey(2).Public().(ed25519.PublicKey)},
			} {
				t.Run(tc.name, func(t *testing.T) {
					if _, err := newVerifier(tc.e, tc.key).Verify(raw, build, bytes.NewReader(binary)); err == nil {
						t.Fatal("replacement accepted")
					}
				})
			}
			// Replace and recompute unsigned fields while retaining the real signature.
			var envelope signedEvidenceBinding
			if err := json.Unmarshal(raw, &envelope); err != nil {
				t.Fatal(err)
			}
			var record evidenceBinding
			if err := json.Unmarshal(envelope.Record, &record); err != nil {
				t.Fatal(err)
			}
			record.Challenge = fresh.Challenge
			envelope.Record, _ = json.Marshal(record)
			forged, _ := json.Marshal(envelope)
			if _, err := newVerifier(fresh, pub).Verify(forged, build, bytes.NewReader(binary)); err == nil {
				t.Fatal("rebound challenge accepted")
			}
			// A new signature from an untrusted replacement key is not authority.
			forged, err = sign(c, e, build, bytes.NewReader(binary), bindingKey(2))
			if err != nil {
				t.Fatal(err)
			}
			for name, bad := range map[string][]byte{"replacement signature": forged, "duplicate field": append([]byte("{\"signature\":\"x\","), raw[1:]...), "trailing whitespace": append(bytes.Clone(raw), '\n'), "unknown field": append([]byte("{\"extra\":1,"), raw[1:]...)} {
				t.Run(name, func(t *testing.T) {
					if _, err := newVerifier(e, pub).Verify(bad, build, bytes.NewReader(binary)); err == nil {
						t.Fatal("noncanonical or unauthenticated binding")
					}
				})
			}
			for _, tc := range []struct {
				name string
				b, a []byte
			}{
				{"build bytes replaced", append(bytes.Clone(build), ' '), binary}, {"binary bytes replaced", build, append(bytes.Clone(binary), 'x')}, {"empty artifact", build, nil},
			} {
				t.Run(tc.name, func(t *testing.T) {
					if _, err := newVerifier(e, pub).Verify(raw, tc.b, bytes.NewReader(tc.a)); err == nil {
						t.Fatal("replaced input accepted")
					}
					if b, err := sign(c, e, tc.b, bytes.NewReader(tc.a), key); err == nil || b != nil {
						t.Fatal("replaced input signed")
					}
				})
			}
			for name, alter := range map[string]func(*Config){"source forgery": func(c *Config) { c.Runtime.EffectiveConfig.ModeSource = "cli" }, "consumer drift": func(c *Config) { c.MCP.MaxConcurrentRequests++ }, "missing authority": func(c *Config) { c.Runtime = RuntimeConfig{} }} {
				t.Run(name, func(t *testing.T) {
					copy := *c
					alter(&copy)
					if b, err := sign(&copy, e, build, bytes.NewReader(binary), key); err == nil || b != nil {
						t.Fatal("invalid loader signed")
					}
				})
			}
			// Independently pinned but flavor/target-mismatched metadata must fail.
			wrongBuild := bytes.Replace(build, []byte(target), []byte("./cmd/other"), 1)
			wrong := e
			wrong.BuildSHA256 = bindingHash(wrongBuild)
			if b, err := sign(c, wrong, wrongBuild, bytes.NewReader(binary), key); err == nil || b != nil {
				t.Fatal("wrong build target signed")
			}
			if _, err := NewEvidenceBindingVerifier(e, nil); err == nil {
				t.Fatal("absent trust key accepted")
			}
			bad := e
			bad.Challenge = ""
			if _, err := NewEvidenceBindingVerifier(bad, pub); err == nil {
				t.Fatal("missing challenge accepted")
			}
			// Even concurrent copies of the valid response can only be accepted once.
			concurrent := newVerifier(e, pub)
			start := make(chan struct{})
			results := make(chan bool, 2)
			var wg sync.WaitGroup
			for i := 0; i < 2; i++ {
				wg.Add(1)
				go func() {
					defer wg.Done()
					<-start
					_, err := concurrent.Verify(raw, build, bytes.NewReader(binary))
					results <- err == nil
				}()
			}
			close(start)
			wg.Wait()
			close(results)
			n := 0
			for ok := range results {
				if ok {
					n++
				}
			}
			if n != 1 {
				t.Fatalf("accepted %d responses", n)
			}
		})
	}
}
