// Command integratedartifactfixture signs local test evidence only. Fixed key,
// fixed config and challenge arguments are never production collector material.
package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"

	"github.com/openai/tunnel-client/pkg/artifactprovenance"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func read(p string) []byte { b, err := os.ReadFile(p); must(err); return b }
func hash(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
func main() {
	if len(os.Args) != 7 {
		panic("usage: fixture source build binary challenge output flavor")
	}
	source, build, binary := read(os.Args[1]), read(os.Args[2]), read(os.Args[3])
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": "tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		"CONTROL_PLANE_API_KEY": "artifact-fixture-secret", "MCP_COMMAND": "nonexistent-artifact-probe hidden-argument"}
	flavor := runtimeconfig.Flavor(os.Args[6])
	cfg, err := runtimeconfig.Load(nil, flavor, func(k string) (string, bool) { v, ok := env[k]; return v, ok })
	must(err)
	digest, err := cfg.Runtime.EffectiveConfig.SHA256()
	must(err)
	e := artifactprovenance.Expectation{SourceSHA256: hash(source), Config: runtimeconfig.EvidenceExpectation{
		Flavor: flavor, ConfigSHA256: digest, BuildSHA256: hash(build), ArtifactSHA256: hash(binary), Challenge: os.Args[4],
	}}
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{31}, ed25519.SeedSize))
	signed, err := cfg.Runtime.SignEffectiveConfigBinding(cfg.MCP, e.Config, build, bytes.NewReader(binary), key)
	must(err)
	v, err := artifactprovenance.NewVerifier(e, key.Public().(ed25519.PublicKey))
	must(err)
	record, err := v.Capture(artifactprovenance.Inputs{Source: source, Build: build, Artifact: binary, SignedConfig: signed})
	must(err)
	must(os.WriteFile(filepath.Join(os.Args[5], "signed-config.json"), signed, 0600))
	must(os.WriteFile(filepath.Join(os.Args[5], "artifact-record.json"), record, 0600))
}
