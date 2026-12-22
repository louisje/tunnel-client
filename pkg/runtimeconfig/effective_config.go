package runtimeconfig

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"

	"github.com/spf13/pflag"
)

// EffectiveConfigRecord is an allowlisted startup policy snapshot, not a full config dump.
type EffectiveConfigRecord struct {
	Schema                int    `json:"schema"`
	Flavor                Flavor `json:"flavor"`
	Mode                  string `json:"stdio_forwarding_mode"`
	ModeSource            string `json:"stdio_forwarding_mode_source"`
	MaxConcurrentRequests int    `json:"max_concurrent_requests"`
	ConcurrencySource     string `json:"max_concurrent_requests_source"`
	SendInitialized       bool   `json:"stdio_send_initialized_notification"`
	InitializationSource  string `json:"stdio_send_initialized_notification_source"`
}

func effectiveConfigRecord(fs *pflag.FlagSet, flavor Flavor, m MCPConfig, sources map[string]string) EffectiveConfigRecord {
	source := func(flag, key string) string {
		if fs.Changed(flag) {
			return "cli"
		}
		if s := sources[key]; s != "" {
			return s
		}
		return "default"
	}
	return EffectiveConfigRecord{1, flavor, m.StdioForwardingMode, source("mcp.stdio-forwarding-mode", "MCP_STDIO_FORWARDING_MODE"), m.MaxConcurrentRequests, source("mcp.max-concurrent-requests", "MCP_MAX_CONCURRENT_REQUESTS"), m.StdioSendInitializedNotification, source("mcp.stdio-send-initialized-notification", "MCP_STDIO_SEND_INITIALIZED_NOTIFICATION")}
}
func (r EffectiveConfigRecord) Canonical() ([]byte, error) {
	valid := func(s string) bool {
		switch s {
		case "default", "yaml", "profile", "environment", "cli":
			return true
		}
		return false
	}
	if r.Schema != 1 || (r.Flavor != FlavorFull && r.Flavor != FlavorRuntime && r.Flavor != FlavorRuntimeCloudflared) || (r.Mode != "serialized" && r.Mode != "multiplexed") || r.MaxConcurrentRequests <= 0 || !valid(r.ModeSource) || !valid(r.ConcurrencySource) || !valid(r.InitializationSource) || (r.Mode == "multiplexed" && r.ModeSource == "default") || (r.ConcurrencySource == "default" && r.MaxConcurrentRequests != defaultMCPMaxConcurrentRequests) || (r.InitializationSource == "default" && r.SendInitialized) {
		return nil, fmt.Errorf("invalid effective config record")
	}
	return json.Marshal(r)
}
func (r EffectiveConfigRecord) SHA256() (string, error) {
	b, err := r.Canonical()
	if err != nil {
		return "", err
	}
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:]), nil
}

// VerifyEffectiveConfig compares exact canonical bytes to an independently pinned digest.
// A digest supplied by the same untrusted source is not an authority.
func VerifyEffectiveConfig(raw []byte, expected string) (EffectiveConfigRecord, error) {
	var r EffectiveConfigRecord
	if err := json.Unmarshal(raw, &r); err != nil {
		return EffectiveConfigRecord{}, fmt.Errorf("invalid effective config encoding")
	}
	b, err := r.Canonical()
	if err != nil || !bytes.Equal(b, raw) {
		return EffectiveConfigRecord{}, fmt.Errorf("noncanonical effective config record")
	}
	digest, _ := r.SHA256()
	if digest != expected {
		return EffectiveConfigRecord{}, fmt.Errorf("effective config digest mismatch")
	}
	return r, nil
}

// ValidateEffectiveConfig checks the loader-owned pin and the actual consumer values.
// Legacy programmatic configs have no provenance; an asserted record without a pin is rejected.
func (r RuntimeConfig) ValidateEffectiveConfig(m MCPConfig, flavors ...Flavor) error {
	if r.effectiveConfigDigest == "" {
		if r.EffectiveConfig == (EffectiveConfigRecord{}) {
			return nil
		}
		return fmt.Errorf("missing effective config authority")
	}
	b, err := r.EffectiveConfig.Canonical()
	if err != nil {
		return err
	}
	record, err := VerifyEffectiveConfig(b, r.effectiveConfigDigest)
	if err != nil {
		return err
	}
	allowed := false
	for _, f := range flavors {
		if record.Flavor == f {
			allowed = true
		}
	}
	if !allowed || record.Mode != m.StdioForwardingMode || record.MaxConcurrentRequests != m.MaxConcurrentRequests || record.SendInitialized != m.StdioSendInitializedNotification {
		return fmt.Errorf("effective config consumer mismatch")
	}
	return nil
}
