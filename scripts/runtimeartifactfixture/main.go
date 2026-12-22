// Command runtimeartifactfixture validates actual locally built binary snapshots.
// It deliberately uses fixture keys and independently prepared local pins, not
// production credentials or an authenticated release receipt.
package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"

	"github.com/openai/tunnel-client/pkg/artifactprovenance"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func check(ok bool, name string) {
	if !ok {
		panic(name)
	}
	fmt.Println("PASS", name)
}
func hash(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
func read(p string) []byte { b, err := os.ReadFile(p); must(err); return b }
func main() {
	if len(os.Args) != 2 {
		panic("usage: runtimeartifactfixture <local evidence dir>")
	}
	dir := os.Args[1]
	source := read(filepath.Join(dir, "source.json"))
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{31}, ed25519.SeedSize))
	pub := key.Public().(ed25519.PublicKey)
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": "tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "CONTROL_PLANE_API_KEY": "artifact-fixture-secret", "MCP_COMMAND": "nonexistent-artifact-probe hidden-argument"}
	lookup := func(k string) (string, bool) { v, ok := env[k]; return v, ok }
	for _, f := range []runtimeconfig.Flavor{runtimeconfig.FlavorFull, runtimeconfig.FlavorRuntime, runtimeconfig.FlavorRuntimeCloudflared} {
		name := string(f)
		binaryPath := filepath.Join(dir, name)
		artifact := read(binaryPath)
		build := read(filepath.Join(dir, name+".build.json"))
		cfg, err := runtimeconfig.Load(nil, f, lookup)
		must(err)
		digest, err := cfg.Runtime.EffectiveConfig.SHA256()
		must(err)
		// Execute only the trusted locally built fixture in no-start diagnostic mode.
		cmd := exec.Command(binaryPath, "run", "--effective-config")
		cmd.Dir = dir
		for k, v := range env {
			cmd.Env = append(cmd.Env, k+"="+v)
		}
		output, err := cmd.Output()
		must(err)
		diagnostic, err := cfg.Runtime.EffectiveConfigEvidence(cfg.MCP, f)
		must(err)
		check(bytes.Equal(output, append(diagnostic, '\n')), name+" actual CLI config authority")
		e := artifactprovenance.Expectation{SourceSHA256: hash(source), Config: runtimeconfig.EvidenceExpectation{Flavor: f, ConfigSHA256: digest, BuildSHA256: hash(build), ArtifactSHA256: hash(artifact), Challenge: hash([]byte("fixture " + name))}}
		sign := func(e artifactprovenance.Expectation, build, binary []byte) []byte {
			b, err := cfg.Runtime.SignEffectiveConfigBinding(cfg.MCP, e.Config, build, bytes.NewReader(binary), key)
			must(err)
			return b
		}
		in := artifactprovenance.Inputs{Source: source, Build: build, Artifact: artifact, SignedConfig: sign(e, build, artifact)}
		newV := func(e artifactprovenance.Expectation) *artifactprovenance.Verifier {
			v, err := artifactprovenance.NewVerifier(e, pub)
			must(err)
			return v
		}
		record, err := newV(e).Capture(in)
		must(err)
		var r artifactprovenance.Record
		must(json.Unmarshal(record, &r))
		check(r.Flavor == f && r.BinarySHA256 == hash(artifact) && r.ConfigSHA256 == digest && r.SourceSHA256 == hash(source) && r.BuildSHA256 == hash(build), name+" actual artifact identity")
		check(!bytes.Contains(record, []byte("artifact-fixture-secret")) && !bytes.Contains(record, []byte("hidden-argument")), name+" record redaction")
		must(os.WriteFile(filepath.Join(dir, name+".artifact.json"), record, 0600))
		must(os.WriteFile(filepath.Join(dir, name+".signed-config.json"), in.SignedConfig, 0600))
		must(os.WriteFile(filepath.Join(dir, name+".effective-config.json"), output, 0600))
		v := newV(e)
		bad := append(bytes.Clone(record), '\n')
		_, err = v.Verify(bad, hash(bad), in)
		check(err != nil, name+" noncanonical record rejection")
		_, err = v.Verify(record, hash([]byte("wrong record")), in)
		check(err != nil, name+" independent record pin rejection")
		raw, err := v.Verify(record, hash(record), in)
		must(err)
		check(bytes.Equal(raw, record), name+" exact verified canonical record")
		_, err = v.Verify(record, hash(record), in)
		check(err != nil, name+" replay rejection")
		for _, other := range []runtimeconfig.Flavor{runtimeconfig.FlavorFull, runtimeconfig.FlavorRuntime, runtimeconfig.FlavorRuntimeCloudflared} {
			if other == f {
				continue
			}
			// Independent old pin rejects a real, different executable.
			x := in
			x.Artifact = read(filepath.Join(dir, string(other)))
			_, err = newV(e).Capture(x)
			check(err != nil, name+" binary replacement "+string(other))
			// Reauthorize its byte digest and sign it with the expected flavor;
			// actual static Go package metadata must still reject it.
			wrong := e
			wrong.Config.ArtifactSHA256 = hash(x.Artifact)
			x.SignedConfig = sign(wrong, build, x.Artifact)
			_, err = newV(wrong).Capture(x)
			check(err != nil, name+" actual metadata flavor mismatch "+string(other))
		}
		x := in
		x.Source = append(bytes.Clone(source), ' ')
		_, err = newV(e).Capture(x)
		check(err != nil, name+" source replacement")
		x = in
		x.Build = append(bytes.Clone(build), ' ')
		_, err = newV(e).Capture(x)
		check(err != nil, name+" build replacement")
		// Fresh challenge for identical bytes does not change stable artifact identity.
		fresh := e
		fresh.Config.Challenge = hash([]byte("fresh fixture " + name))
		x = in
		x.SignedConfig = sign(fresh, build, artifact)
		raw, err = newV(fresh).Capture(x)
		must(err)
		check(bytes.Equal(raw, record), name+" fresh challenge stable identity")
		// Byte variant retains inspectable Go metadata but is not the original
		// artifact. This models a changed rebuild; no claim of its build origin.
		x = in
		x.Artifact = append(bytes.Clone(artifact), byte(0x42))
		_, err = newV(e).Capture(x)
		check(err != nil, name+" changed bytes old pin rejection")
		variant := fresh
		variant.Config.ArtifactSHA256 = hash(x.Artifact)
		x.SignedConfig = sign(variant, build, x.Artifact)
		raw, err = newV(variant).Capture(x)
		must(err)
		check(!bytes.Equal(raw, record), name+" changed bytes distinct identity")
		_, err = newV(variant).Verify(record, hash(record), x)
		check(err != nil, name+" old record rejects new byte identity")
		// A same-command actual runtime rebuild is captured separately by driver.
		if f == runtimeconfig.FlavorRuntime {
			x = in
			x.Artifact = read(filepath.Join(dir, "runtime-rebuild"))
			rebuild := fresh
			rebuild.Config.ArtifactSHA256 = hash(x.Artifact)
			x.SignedConfig = sign(rebuild, build, x.Artifact)
			raw, err = newV(rebuild).Capture(x)
			must(err)
			check(bytes.Equal(raw, record) == bytes.Equal(x.Artifact, artifact), name+" actual rebuild identity follows bytes")
			must(os.WriteFile(filepath.Join(dir, "runtime-rebuild.artifact.json"), raw, 0600))
		}
	}
}
