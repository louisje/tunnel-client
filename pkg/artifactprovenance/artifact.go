// Package artifactprovenance binds local runtime binary identity to independently
// verified source/build records and signed effective config evidence.
package artifactprovenance

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"debug/buildinfo"
	"encoding/hex"
	"encoding/json"
	"errors"
	"regexp"
	"runtime/debug"
	"slices"
	"strings"

	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

const maxArtifactBytes = 256 << 20
const maxSourceBytes = 32 << 20
const maxBuildBytes = 1 << 20
const maxRecordBytes = 16 << 10

var errIdentity = errors.New("runtime artifact identity verification failed")
var goVersion = regexp.MustCompile(`^go[0-9]+\.[0-9]+\.[0-9]+$`)
var headPattern = regexp.MustCompile(`^([0-9a-f]{40}|[0-9a-f]{64})$`)

func digest(raw []byte) string {
	h := sha256.Sum256(raw)
	return hex.EncodeToString(h[:])
}
func validDigest(s string) bool {
	raw, err := hex.DecodeString(s)
	return err == nil && len(raw) == sha256.Size && hex.EncodeToString(raw) == s && s != strings.Repeat("0", 64)
}

// Expectation is independent of the offered evidence. The source and build
// digests must pin records already fully verified by the existing provenance
// pipeline; this package is not a source inventory or build resolver.
type Expectation struct {
	SourceSHA256 string
	Config       runtimeconfig.EvidenceExpectation
}

// Inputs must be immutable for the duration of verification. Artifact is a
// complete bounded byte snapshot; the same bytes feed the digest, static Go
// metadata parser and config binding verifier. No executable is launched.
type Inputs struct {
	Source, Build, Artifact, SignedConfig []byte
}

// Record describes a specific binary and startup policy, not a running process.
// A fresh challenge/signature for identical inputs leaves the identity stable.
type Record struct {
	Schema            int                  `json:"schema"`
	Flavor            runtimeconfig.Flavor `json:"flavor"`
	Target            string               `json:"target"`
	SourceSHA256      string               `json:"source_sha256"`
	SourceHEAD        string               `json:"source_head"`
	SourceDirty       bool                 `json:"source_dirty"`
	BuildSHA256       string               `json:"build_sha256"`
	ConfigSHA256      string               `json:"config_sha256"`
	BinarySHA256      string               `json:"binary_sha256"`
	BinaryBytes       int                  `json:"binary_bytes"`
	GoVersion         string               `json:"go_version"`
	GOOS              string               `json:"goos"`
	GOARCH            string               `json:"goarch"`
	ArchitectureLevel string               `json:"architecture_level"`
}

type sourceRecord struct {
	Schema  int    `json:"schemaVersion"`
	Scope   string `json:"scope"`
	HEAD    string `json:"head"`
	Dirty   *bool  `json:"dirty"`
	Release *bool  `json:"release"`
}
type buildRecord struct {
	Schema       int                  `json:"schemaVersion"`
	SourceSHA256 string               `json:"sourceSHA256"`
	Flavor       runtimeconfig.Flavor `json:"flavor"`
	Target       string               `json:"target"`
	Toolchain    struct {
		Version        string `json:"version"`
		LauncherSHA256 string `json:"launcherSHA256"`
	} `json:"toolchain"`
	Effective         map[string]string `json:"effective"`
	Flags             []string          `json:"flags"`
	Locks             map[string]string `json:"locks"`
	EnvironmentPolicy string            `json:"environmentPolicy"`
}

func targetFor(f runtimeconfig.Flavor) string {
	switch f {
	case runtimeconfig.FlavorFull:
		return "./cmd/client"
	case runtimeconfig.FlavorRuntime:
		return "./cmd/client-runtime"
	case runtimeconfig.FlavorRuntimeCloudflared:
		return "./cmd/client-runtime-cloudflared"
	default:
		return ""
	}
}

func checkMetadata(b buildRecord, info *debug.BuildInfo) (string, error) {
	e := b.Effective
	archKey := ""
	switch e["GOARCH"] {
	case "amd64":
		archKey = "GOAMD64"
	case "arm64":
		archKey = "GOARM64"
	default:
		return "", errIdentity
	}
	switch e["GOOS"] {
	case "linux", "darwin", "windows":
	default:
		return "", errIdentity
	}
	arch := e[archKey]
	if arch == "" || info == nil || info.GoVersion != b.Toolchain.Version || info.Path != "github.com/openai/tunnel-client/"+strings.TrimPrefix(b.Target, "./") || info.Main.Path != "github.com/openai/tunnel-client" {
		return "", errIdentity
	}
	expected := map[string]string{"GOOS": e["GOOS"], "GOARCH": e["GOARCH"], "CGO_ENABLED": "0", "-trimpath": "true", "-buildmode": "exe", "-compiler": "gc", archKey: arch}
	actual := map[string]string{}
	for _, s := range info.Settings {
		if _, exists := actual[s.Key]; exists || strings.HasPrefix(s.Key, "vcs.") {
			return "", errIdentity
		}
		actual[s.Key] = s.Value
	}
	for k, want := range expected {
		if actual[k] != want {
			return "", errIdentity
		}
	}
	if actual["-race"] == "true" || actual["-msan"] == "true" || actual["-asan"] == "true" {
		return "", errIdentity
	}
	return arch, nil
}

func prepare(in Inputs, e Expectation) (Record, error) {
	var zero Record
	if len(in.Source) == 0 || len(in.Source) > maxSourceBytes || len(in.Build) == 0 || len(in.Build) > maxBuildBytes || len(in.Artifact) == 0 || len(in.Artifact) > maxArtifactBytes || len(in.SignedConfig) == 0 || len(in.SignedConfig) > maxRecordBytes ||
		!validDigest(e.SourceSHA256) || digest(in.Source) != e.SourceSHA256 || digest(in.Build) != e.Config.BuildSHA256 || digest(in.Artifact) != e.Config.ArtifactSHA256 {
		return zero, errIdentity
	}
	var s sourceRecord
	var b buildRecord
	if json.Unmarshal(in.Source, &s) != nil || json.Unmarshal(in.Build, &b) != nil ||
		s.Schema != 1 || s.Scope != "git-visible-working-tree" || !headPattern.MatchString(s.HEAD) || s.Dirty == nil || s.Release == nil || (*s.Dirty && *s.Release) ||
		b.Schema != 1 || b.SourceSHA256 != e.SourceSHA256 || b.Flavor != e.Config.Flavor || targetFor(b.Flavor) == "" || b.Target != targetFor(b.Flavor) ||
		!goVersion.MatchString(b.Toolchain.Version) || b.Effective["GOVERSION"] != b.Toolchain.Version || !validDigest(b.Toolchain.LauncherSHA256) ||
		b.EnvironmentPolicy != "offline-go-v1" || !slices.Equal(b.Flags, []string{"-trimpath", "-buildvcs=false", "-mod=readonly"}) ||
		len(b.Locks) != 2 || !validDigest(b.Locks["go.mod"]) || !validDigest(b.Locks["go.sum"]) {
		return zero, errIdentity
	}
	for k, want := range map[string]string{"CGO_ENABLED": "0", "GOFLAGS": "", "GOWORK": "off", "GOTOOLCHAIN": "local", "GOENV": "", "GOEXPERIMENT": ""} {
		if got, ok := b.Effective[k]; !ok || got != want {
			return zero, errIdentity
		}
	}
	info, err := buildinfo.Read(bytes.NewReader(in.Artifact))
	if err != nil {
		return zero, errIdentity
	}
	arch, err := checkMetadata(b, info)
	if err != nil {
		return zero, err
	}
	return Record{1, b.Flavor, b.Target, e.SourceSHA256, s.HEAD, *s.Dirty, e.Config.BuildSHA256, e.Config.ConfigSHA256, e.Config.ArtifactSHA256, len(in.Artifact), b.Toolchain.Version, b.Effective["GOOS"], b.Effective["GOARCH"], arch}, nil
}

// Verifier accepts a single successful identity exchange via the existing
// challenge-bound config verifier. Caller must allocate fresh challenges across
// verifier instances/restarts and independently authorize the expected pins.
type Verifier struct {
	expected Expectation
	config   *runtimeconfig.EvidenceBindingVerifier
}

func NewVerifier(e Expectation, key ed25519.PublicKey) (*Verifier, error) {
	if !validDigest(e.SourceSHA256) {
		return nil, errIdentity
	}
	v, err := runtimeconfig.NewEvidenceBindingVerifier(e.Config, key)
	if err != nil {
		return nil, errIdentity
	}
	return &Verifier{e, v}, nil
}

// Capture constructs canonical bytes only after external binding verification.
func (v *Verifier) Capture(in Inputs) ([]byte, error) {
	return v.verify(nil, "", false, in)
}

// Verify reconstructs the record from actual inputs, requires exact canonical
// bytes and an independent record digest, then verifies signed config evidence.
func (v *Verifier) Verify(raw []byte, expectedRecordSHA256 string, in Inputs) ([]byte, error) {
	return v.verify(raw, expectedRecordSHA256, true, in)
}
func (v *Verifier) verify(raw []byte, expectedRecordSHA256 string, requireRecord bool, in Inputs) ([]byte, error) {
	if v == nil || v.config == nil {
		return nil, errIdentity
	}
	r, err := prepare(in, v.expected)
	if err != nil {
		return nil, errIdentity
	}
	canonical, err := json.Marshal(r)
	if err != nil {
		return nil, errIdentity
	}
	if requireRecord && (len(raw) > maxRecordBytes || !validDigest(expectedRecordSHA256) || digest(raw) != expectedRecordSHA256 || !bytes.Equal(raw, canonical)) {
		return nil, errIdentity
	}
	if _, err = v.config.Verify(in.SignedConfig, in.Build, bytes.NewReader(in.Artifact)); err != nil {
		return nil, errIdentity
	}
	return canonical, nil
}
