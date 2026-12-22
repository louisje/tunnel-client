package runtimecli

import (
	"errors"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/spf13/pflag"
	"io"
)

const EffectiveConfigFlag = "effective-config"

// RegisterEffectiveConfigFlag adds an explicit diagnostics-only run mode.
func RegisterEffectiveConfigFlag(fs *pflag.FlagSet) {
	fs.Bool(EffectiveConfigFlag, false, "Print verified redacted effective config JSON and exit without starting services")
}

func EffectiveConfigRequested(fs *pflag.FlagSet) bool {
	v, _ := fs.GetBool(EffectiveConfigFlag)
	return v
}

// WriteEffectiveConfig emits one JSON line only after checking loader authority.
// Do not propagate configuration or writer errors which may contain secrets.
func WriteEffectiveConfig(w io.Writer, r runtimeconfig.RuntimeConfig, m runtimeconfig.MCPConfig, f runtimeconfig.Flavor) error {
	b, err := r.EffectiveConfigEvidence(m, f)
	if err != nil {
		return errors.New("effective config authority verification failed")
	}
	b = append(b, '\n')
	n, err := w.Write(b)
	if err != nil || n != len(b) {
		return errors.New("effective config output failed")
	}
	return nil
}

func EffectiveConfigLoadError() error {
	return errors.New("effective config unavailable: configuration validation failed")
}
