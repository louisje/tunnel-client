// Command authoritygrantfixture uses deterministic LOCAL TEST keys only.
// Never deploy these keys or this command as an external authority.
package main

import (
	"bytes"
	"crypto/ed25519"
	"os"
)

func main() {
	if len(os.Args) != 3 && len(os.Args) != 4 {
		panic("usage: authoritygrantfixture root|collector public|grant-file")
	}
	var fill byte = 73
	if os.Args[1] == "collector" {
		fill = 31
	} else if os.Args[1] == "next" {
		fill = 74
	} else if os.Args[1] != "root" {
		panic("unknown test key")
	}
	key := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{fill}, ed25519.SeedSize))
	if os.Args[2] == "public" {
		_, _ = os.Stdout.Write(key.Public().(ed25519.PublicKey))
		return
	}
	raw, err := os.ReadFile(os.Args[2])
	if err != nil {
		panic(err)
	}
	domain := "tunnel-client/external-artifact-authority/v1\x00"
	if len(os.Args) == 4 {
		switch os.Args[3] {
		case "rotation":
			domain = "tunnel-client/authority-rotation/v1\x00"
		case "transition":
			domain = "tunnel-client/authority-transition/v1\x00"
		case "receipt":
			domain = "tunnel-client/external-acceptance-receipt/v1\x00"
		default:
			panic("unknown domain")
		}
	}
	sig := ed25519.Sign(key, append([]byte(domain), raw...))
	if _, err = os.Stdout.Write(sig); err != nil {
		panic(err)
	}
}
