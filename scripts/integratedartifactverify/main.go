// Command integratedartifactverify bridges immutable framed evidence to the
// existing L6.4a verifier. The caller must trust this executable and its pins.
package main

import (
	"bytes"
	"crypto/ed25519"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"

	"github.com/openai/tunnel-client/pkg/artifactprovenance"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

type header struct {
	SourceSHA256                                                                        string
	Flavor                                                                              runtimeconfig.Flavor
	ConfigSHA256, BuildSHA256, BinarySHA256, Challenge, ArtifactRecordSHA256, PublicKey string
}

var errRejected = errors.New("artifact authority rejected")

func frame(r io.Reader, max uint32) ([]byte, error) {
	var n uint32
	if err := binary.Read(r, binary.BigEndian, &n); err != nil || n == 0 || n > max {
		return nil, errRejected
	}
	b := make([]byte, n)
	if _, err := io.ReadFull(r, b); err != nil {
		return nil, errRejected
	}
	return b, nil
}

// The header is a transport of independently supplied expectations, not an
// alternative authority. Reject duplicate, aliased, missing and null fields.
func decodeHeader(raw []byte) (header, error) {
	var h header
	d := json.NewDecoder(bytes.NewReader(raw))
	token, err := d.Token()
	if err != nil || token != json.Delim('{') {
		return h, errRejected
	}
	fields := map[string]*string{
		"SourceSHA256": &h.SourceSHA256, "ConfigSHA256": &h.ConfigSHA256,
		"BuildSHA256": &h.BuildSHA256, "BinarySHA256": &h.BinarySHA256,
		"Challenge": &h.Challenge, "ArtifactRecordSHA256": &h.ArtifactRecordSHA256,
		"PublicKey": &h.PublicKey,
	}
	var flavor string
	fields["Flavor"] = &flavor
	for d.More() {
		key, err := d.Token()
		name, ok := key.(string)
		dst, exists := fields[name]
		if err != nil || !ok || !exists {
			return h, errRejected
		}
		var value *string
		if d.Decode(&value) != nil || value == nil || *value == "" {
			return h, errRejected
		}
		*dst = *value
		delete(fields, name)
	}
	token, err = d.Token()
	if err != nil || token != json.Delim('}') || len(fields) != 0 || d.Decode(new(any)) != io.EOF {
		return h, errRejected
	}
	h.Flavor = runtimeconfig.Flavor(flavor)
	return h, nil
}

func verify(r io.Reader) ([]byte, error) {
	hraw, err := frame(r, 4096)
	if err != nil {
		return nil, err
	}
	h, err := decodeHeader(hraw)
	if err != nil {
		return nil, errRejected
	}
	key, err := hex.DecodeString(h.PublicKey)
	if err != nil || len(key) != ed25519.PublicKeySize {
		return nil, errRejected
	}
	limits := []uint32{32 << 20, 1 << 20, 256 << 20, 16 << 10, 16 << 10}
	parts := make([][]byte, len(limits))
	for i, max := range limits {
		parts[i], err = frame(r, max)
		if err != nil {
			return nil, err
		}
	}
	var extra [1]byte
	if n, err := r.Read(extra[:]); n != 0 || err != io.EOF {
		return nil, errRejected
	}
	e := artifactprovenance.Expectation{SourceSHA256: h.SourceSHA256, Config: runtimeconfig.EvidenceExpectation{
		Flavor: h.Flavor, ConfigSHA256: h.ConfigSHA256, BuildSHA256: h.BuildSHA256,
		ArtifactSHA256: h.BinarySHA256, Challenge: h.Challenge,
	}}
	v, err := artifactprovenance.NewVerifier(e, ed25519.PublicKey(key))
	if err != nil {
		return nil, err
	}
	return v.Verify(parts[4], h.ArtifactRecordSHA256, artifactprovenance.Inputs{
		Source: parts[0], Build: parts[1], Artifact: parts[2], SignedConfig: parts[3],
	})
}

// Authority grants use a separate domain and key from runtimeconfig's
// collector signature. The Python ledger independently pins this executable.
const authorityDomain = "tunnel-client/external-artifact-authority/v1\x00"

func verifyGrant(r io.Reader) ([]byte, error) {
	return verifyAuthority(r, authorityDomain, "authority-grant-v1")
}

func verifyAuthority(r io.Reader, domain, marker string) ([]byte, error) {
	key, err := frame(r, ed25519.PublicKeySize)
	if err != nil || len(key) != ed25519.PublicKeySize {
		return nil, errRejected
	}
	raw, err := frame(r, 16<<10)
	if err != nil {
		return nil, errRejected
	}
	sig, err := frame(r, ed25519.SignatureSize)
	if err != nil || len(sig) != ed25519.SignatureSize {
		return nil, errRejected
	}
	var extra [1]byte
	if n, err := r.Read(extra[:]); n != 0 || err != io.EOF {
		return nil, errRejected
	}
	if !ed25519.Verify(ed25519.PublicKey(key), append([]byte(domain), raw...), sig) {
		return nil, errRejected
	}
	return []byte(marker), nil
}

func main() {
	var raw []byte
	var err error
	switch {
	case len(os.Args) == 1:
		raw, err = verify(os.Stdin)
	case len(os.Args) == 2 && os.Args[1] == "--verify-rotation":
		raw, err = verifyAuthority(os.Stdin, "tunnel-client/authority-rotation/v1\x00", "authority-rotation-v1")
	case len(os.Args) == 2 && os.Args[1] == "--verify-transition":
		raw, err = verifyAuthority(os.Stdin, "tunnel-client/authority-transition/v1\x00", "authority-transition-v1")
	case len(os.Args) == 2 && os.Args[1] == "--verify-receipt":
		raw, err = verifyAuthority(os.Stdin, "tunnel-client/external-acceptance-receipt/v1\x00", "authority-receipt-v1")
	case len(os.Args) == 2 && os.Args[1] == "--verify-grant":
		raw, err = verifyGrant(os.Stdin)
	default:
		err = errRejected
	}
	if err != nil {
		_, _ = os.Stderr.WriteString("artifact authority rejected\n")
		os.Exit(1)
	}
	if _, err = os.Stdout.Write(raw); err != nil {
		os.Exit(1)
	}
}
