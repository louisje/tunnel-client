package runtimeconfig

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"sync"
)

// EvidenceExpectation must be obtained through an independent trusted channel.
// BuildSHA256 pins the exact previously verified build_provenance.py record;
// ArtifactSHA256 pins the actual binary, not its filename or version output.
type EvidenceExpectation struct {
	Flavor                                               Flavor
	ConfigSHA256, BuildSHA256, ArtifactSHA256, Challenge string
}

// NewEvidenceChallenge creates a fresh verifier challenge. Do not reuse across
// verifier instances, processes or restarts.
func NewEvidenceChallenge() (string, error) {
	var nonce [32]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return "", err
	}
	return hex.EncodeToString(nonce[:]), nil
}

type evidenceBinding struct {
	Schema         int             `json:"schema"`
	Flavor         Flavor          `json:"flavor"`
	Config         json.RawMessage `json:"config"`
	ConfigSHA256   string          `json:"config_sha256"`
	BuildSHA256    string          `json:"build_sha256"`
	ArtifactSHA256 string          `json:"artifact_sha256"`
	Challenge      string          `json:"challenge"`
}
type signedEvidenceBinding struct {
	Record    json.RawMessage `json:"record"`
	Signature string          `json:"signature"`
}

const bindingDomain = "tunnel-client/effective-config-binding/v1\x00"

var errEvidenceBinding = errors.New("effective config evidence binding verification failed")

func validEvidenceDigest(s string) bool {
	b, err := hex.DecodeString(s)
	return err == nil && len(b) == 32 && hex.EncodeToString(b) == s && s != string(bytes.Repeat([]byte{'0'}, 64))
}
func (e EvidenceExpectation) valid() bool {
	return (e.Flavor == FlavorFull || e.Flavor == FlavorRuntime || e.Flavor == FlavorRuntimeCloudflared) &&
		validEvidenceDigest(e.ConfigSHA256) && validEvidenceDigest(e.BuildSHA256) &&
		validEvidenceDigest(e.ArtifactSHA256) && validEvidenceDigest(e.Challenge)
}

// checkBuildArtifact validates bytes against independent pins. The caller
// remains responsible for authenticating and semantically verifying the build
// record before pinning it, and supplying an immutable artifact snapshot.
func checkBuildArtifact(e EvidenceExpectation, build []byte, artifact io.Reader) error {
	if !e.valid() || len(build) > 1<<20 || artifact == nil {
		return errEvidenceBinding
	}
	h := sha256.Sum256(build)
	if hex.EncodeToString(h[:]) != e.BuildSHA256 {
		return errEvidenceBinding
	}
	var metadata struct {
		Schema int    `json:"schemaVersion"`
		Flavor Flavor `json:"flavor"`
		Target string `json:"target"`
		Source string `json:"sourceSHA256"`
	}
	target := map[Flavor]string{FlavorFull: "./cmd/client", FlavorRuntime: "./cmd/client-runtime", FlavorRuntimeCloudflared: "./cmd/client-runtime-cloudflared"}
	if json.Unmarshal(build, &metadata) != nil || metadata.Schema != 1 || metadata.Flavor != e.Flavor || metadata.Target != target[e.Flavor] || !validEvidenceDigest(metadata.Source) {
		return errEvidenceBinding
	}
	digest := sha256.New()
	if n, err := io.Copy(digest, artifact); err != nil || n == 0 || hex.EncodeToString(digest.Sum(nil)) != e.ArtifactSHA256 {
		return errEvidenceBinding
	}
	return nil
}

// SignEffectiveConfigBinding is for a trusted collector, not an untrusted CLI
// or a signing oracle. The collector checks loader authority and independently
// approved config/build/artifact pins before signing with its provisioned key.
// This is not proof of live execution or of the build record's origin.
func (r RuntimeConfig) SignEffectiveConfigBinding(m MCPConfig, e EvidenceExpectation, build []byte, artifact io.Reader, key ed25519.PrivateKey) ([]byte, error) {
	if len(key) != ed25519.PrivateKeySize || r.effectiveConfigDigest != e.ConfigSHA256 || r.effectiveConfigDigest == "" ||
		r.ValidateEffectiveConfig(m, e.Flavor) != nil || checkBuildArtifact(e, build, artifact) != nil {
		return nil, errEvidenceBinding
	}
	config, err := r.EffectiveConfig.Canonical()
	if err != nil {
		return nil, errEvidenceBinding
	}
	record, err := json.Marshal(evidenceBinding{1, e.Flavor, config, e.ConfigSHA256, e.BuildSHA256, e.ArtifactSHA256, e.Challenge})
	if err != nil {
		return nil, errEvidenceBinding
	}
	sig := ed25519.Sign(key, append([]byte(bindingDomain), record...))
	return json.Marshal(signedEvidenceBinding{record, hex.EncodeToString(sig)})
}

// EvidenceBindingVerifier is a single-challenge, single-acceptance verifier.
// Construct a new one with a fresh externally generated challenge per exchange.
// Do not copy the verifier or mutate input byte slices/readers concurrently.
type EvidenceBindingVerifier struct {
	expected EvidenceExpectation
	key      ed25519.PublicKey
	mu       sync.Mutex
	accepted bool
}

func NewEvidenceBindingVerifier(e EvidenceExpectation, key ed25519.PublicKey) (*EvidenceBindingVerifier, error) {
	if !e.valid() || len(key) != ed25519.PublicKeySize {
		return nil, errEvidenceBinding
	}
	return &EvidenceBindingVerifier{expected: e, key: bytes.Clone(key)}, nil
}

// Verify accepts exactly one valid binding; invalid attempts do not consume it.
// The supplied artifact reader is consumed once; success does not authorize
// later use of a mutable path. Replay across verifier lifetimes requires
// independently managed fresh challenges (no persistent replay database).
func (v *EvidenceBindingVerifier) Verify(raw, build []byte, artifact io.Reader) (EffectiveConfigRecord, error) {
	var zero EffectiveConfigRecord
	if len(raw) > 16<<10 || len(v.key) != ed25519.PublicKeySize {
		return zero, errEvidenceBinding
	}
	var envelope signedEvidenceBinding
	var record evidenceBinding
	if json.Unmarshal(raw, &envelope) != nil || json.Unmarshal(envelope.Record, &record) != nil {
		return zero, errEvidenceBinding
	}
	canonical, err := json.Marshal(record)
	outer, outerErr := json.Marshal(envelope)
	sig, sigErr := hex.DecodeString(envelope.Signature)
	if err != nil || outerErr != nil || sigErr != nil || !bytes.Equal(canonical, envelope.Record) || !bytes.Equal(outer, raw) ||
		len(sig) != ed25519.SignatureSize || hex.EncodeToString(sig) != envelope.Signature ||
		!ed25519.Verify(v.key, append([]byte(bindingDomain), canonical...), sig) {
		return zero, errEvidenceBinding
	}
	e := v.expected
	if record.Schema != 1 || record.Flavor != e.Flavor || record.ConfigSHA256 != e.ConfigSHA256 ||
		record.BuildSHA256 != e.BuildSHA256 || record.ArtifactSHA256 != e.ArtifactSHA256 || record.Challenge != e.Challenge {
		return zero, errEvidenceBinding
	}
	config, err := VerifyEffectiveConfig(record.Config, e.ConfigSHA256)
	if err != nil || config.Flavor != e.Flavor || checkBuildArtifact(e, build, artifact) != nil {
		return zero, errEvidenceBinding
	}
	v.mu.Lock()
	defer v.mu.Unlock()
	if v.accepted {
		return zero, errEvidenceBinding
	}
	v.accepted = true
	return config, nil
}
