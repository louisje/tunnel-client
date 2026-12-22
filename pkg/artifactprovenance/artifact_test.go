package artifactprovenance

import (
	"runtime/debug"
	"testing"

	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

func TestRuntimeBuildMetadataPolicy(t *testing.T) {
	for _, f := range []runtimeconfig.Flavor{runtimeconfig.FlavorFull, runtimeconfig.FlavorRuntime, runtimeconfig.FlavorRuntimeCloudflared} {
		for _, platform := range []struct{ os, arch, key, level string }{{"linux", "arm64", "GOARM64", "v8.0"}, {"darwin", "amd64", "GOAMD64", "v1"}, {"windows", "amd64", "GOAMD64", "v1"}} {
			t.Run(string(f)+"/"+platform.os, func(t *testing.T) {
				b := buildRecord{Flavor: f, Target: targetFor(f), Effective: map[string]string{"GOOS": platform.os, "GOARCH": platform.arch, platform.key: platform.level}}
				b.Toolchain.Version = "go1.27.5"
				info := debug.BuildInfo{GoVersion: b.Toolchain.Version, Path: "github.com/openai/tunnel-client/" + b.Target[2:], Main: debug.Module{Path: "github.com/openai/tunnel-client"}, Settings: []debug.BuildSetting{{Key: "GOOS", Value: platform.os}, {Key: "GOARCH", Value: platform.arch}, {Key: "CGO_ENABLED", Value: "0"}, {Key: "-trimpath", Value: "true"}, {Key: "-buildmode", Value: "exe"}, {Key: "-compiler", Value: "gc"}, {Key: platform.key, Value: platform.level}}}
				if arch, err := checkMetadata(b, &info); err != nil || arch != platform.level {
					t.Fatal(arch, err)
				}
				for name, mutate := range map[string]func(*debug.BuildInfo){
					"toolchain mismatch":          func(i *debug.BuildInfo) { i.GoVersion = "go1.27.4" },
					"target mismatch":             func(i *debug.BuildInfo) { i.Path = "github.com/openai/tunnel-client/cmd/else" },
					"module mismatch":             func(i *debug.BuildInfo) { i.Main.Path = "example.invalid/else" },
					"os mismatch":                 func(i *debug.BuildInfo) { i.Settings[0].Value = "plan9" },
					"arch mismatch":               func(i *debug.BuildInfo) { i.Settings[1].Value = "386" },
					"CGO mismatch":                func(i *debug.BuildInfo) { i.Settings[2].Value = "1" },
					"trimpath mismatch":           func(i *debug.BuildInfo) { i.Settings[3].Value = "false" },
					"buildmode mismatch":          func(i *debug.BuildInfo) { i.Settings[4].Value = "shared" },
					"compiler mismatch":           func(i *debug.BuildInfo) { i.Settings[5].Value = "gccgo" },
					"architecture level mismatch": func(i *debug.BuildInfo) { i.Settings[6].Value = "bad" },
					"duplicate field":             func(i *debug.BuildInfo) { i.Settings = append(i.Settings, i.Settings[0]) },
					"VCS metadata": func(i *debug.BuildInfo) {
						i.Settings = append(i.Settings, debug.BuildSetting{Key: "vcs.modified", Value: "true"})
					},
					"race": func(i *debug.BuildInfo) {
						i.Settings = append(i.Settings, debug.BuildSetting{Key: "-race", Value: "true"})
					},
				} {
					t.Run(name, func(t *testing.T) {
						copy := info
						copy.Settings = append([]debug.BuildSetting(nil), info.Settings...)
						mutate(&copy)
						if _, err := checkMetadata(b, &copy); err == nil {
							t.Fatal("invalid metadata accepted")
						}
					})
				}
			})
		}
	}
}

func TestVerifierRejectsMissingAuthority(t *testing.T) {
	if _, err := NewVerifier(Expectation{}, nil); err == nil {
		t.Fatal("missing authority accepted")
	}
	var v Verifier
	if raw, err := v.Capture(Inputs{}); err == nil || raw != nil {
		t.Fatal("zero verifier accepted")
	}
}
