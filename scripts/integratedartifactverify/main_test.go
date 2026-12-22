package main

import (
	"bytes"
	"crypto/ed25519"
	"encoding/binary"
	"strings"
	"testing"
)

func framed(parts ...[]byte) []byte {
	var b bytes.Buffer
	for _, p := range parts {
		_ = binary.Write(&b, binary.BigEndian, uint32(len(p)))
		b.Write(p)
	}
	return b.Bytes()
}

func TestFrameBoundary(t *testing.T) {
	for _, tc := range []struct {
		name string
		raw  []byte
		max  uint32
	}{
		{"empty", framed(nil), 4},
		{"oversize", framed([]byte("12345")), 4},
		{"truncated length", []byte{0, 0, 0}, 4},
		{"truncated data", []byte{0, 0, 0, 3, 'a'}, 4},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := frame(bytes.NewReader(tc.raw), tc.max); err == nil {
				t.Fatal("accepted malformed frame")
			}
		})
	}
	got, err := frame(bytes.NewReader(framed([]byte("1234"))), 4)
	if err != nil || string(got) != "1234" {
		t.Fatal("valid frame rejected")
	}
}

func TestInvalidHeader(t *testing.T) {
	for _, raw := range []string{`{}`, `{"unknown":1}`, `{"PublicKey":"bad"}`, `{}{}`} {
		if _, err := verify(bytes.NewReader(framed([]byte(raw)))); err == nil {
			t.Fatal("accepted invalid header")
		}
	}
}

func TestHeaderExactAuthority(t *testing.T) {
	valid := `{"SourceSHA256":"s","ConfigSHA256":"c","BuildSHA256":"b","BinarySHA256":"a","Challenge":"n","ArtifactRecordSHA256":"r","PublicKey":"p","Flavor":"runtime"}`
	if h, err := decodeHeader([]byte(valid)); err != nil || h.Flavor != "runtime" {
		t.Fatal("valid header rejected")
	}
	for _, tc := range []struct{ name, before, after string }{
		{"duplicate", `"Flavor":"runtime"`, `"Flavor":"full","Flavor":"runtime"`},
		{"case alias", `"Flavor":"runtime"`, `"flavor":"runtime"`},
		{"null", `"Challenge":"n"`, `"Challenge":null`},
		{"empty", `"Challenge":"n"`, `"Challenge":""`},
		{"missing", `,"Flavor":"runtime"`, ""},
		{"unknown", `"Flavor":"runtime"`, `"Flavor":"runtime","Unknown":"x"`},
		{"trailing", "}", "}{}"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := decodeHeader([]byte(strings.Replace(valid, tc.before, tc.after, 1))); err == nil {
				t.Fatal("ambiguous header accepted")
			}
		})
	}
}

func TestExternalGrantDomain(t *testing.T) {
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{73}, ed25519.SeedSize))
	pub := key.Public().(ed25519.PublicKey)
	raw := []byte("fixture authority grant")
	sig := ed25519.Sign(key, append([]byte(authorityDomain), raw...))
	if got, err := verifyGrant(bytes.NewReader(framed(pub, raw, sig))); err != nil || string(got) != "authority-grant-v1" {
		t.Fatal("valid grant rejected")
	}
	for _, tc := range []struct {
		name  string
		parts [][]byte
	}{
		{"changed grant", [][]byte{pub, []byte("changed"), sig}},
		{"wrong key", [][]byte{bytes.Repeat([]byte{31}, 32), raw, sig}},
		{"wrong domain", [][]byte{pub, raw, ed25519.Sign(key, raw)}},
		{"trailing frame", [][]byte{pub, raw, sig, []byte("extra")}},
		{"truncated signature", [][]byte{pub, raw, sig[:63]}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := verifyGrant(bytes.NewReader(framed(tc.parts...))); err == nil {
				t.Fatal("invalid grant accepted")
			}
		})
	}
}

func TestLifecycleDomains(t *testing.T) {
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{91}, 32))
	other := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{92}, 32))
	raw := []byte("canonical fixture transition")
	domains := []string{authorityDomain, "tunnel-client/external-acceptance-receipt/v1\x00", "tunnel-client/authority-rotation/v1\x00", "tunnel-client/authority-transition/v1\x00"}
	for _, domain := range domains {
		t.Run(domain, func(t *testing.T) {
			sig := ed25519.Sign(key, append([]byte(domain), raw...))
			for _, target := range domains {
				_, err := verifyAuthority(bytes.NewReader(framed(key.Public().(ed25519.PublicKey), raw, sig)), target, "ok")
				if (err == nil) != (domain == target) {
					t.Fatal("domain isolation failed")
				}
			}
			if _, err := verifyAuthority(bytes.NewReader(framed(other.Public().(ed25519.PublicKey), raw, sig)), domain, "ok"); err == nil {
				t.Fatal("wrong key accepted")
			}
			if _, err := verifyAuthority(bytes.NewReader(framed(key.Public().(ed25519.PublicKey), []byte("changed"), sig)), domain, "ok"); err == nil {
				t.Fatal("changed payload accepted")
			}
		})
	}
}
