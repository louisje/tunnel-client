package runtimeconfig

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"fmt"

	"github.com/openai/tunnel-client/pkg/tlsconfig"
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
	TLSMinVersion         uint16 `json:"tls_min_version,omitempty"`
	TLSMinSource          string `json:"tls_min_source,omitempty"`
	TLSGlobalSource       string `json:"tls_global_source,omitempty"`
	TLSWarnBelow          uint16 `json:"tls_warn_below,omitempty"`
	TLSWarnSource         string `json:"tls_warn_source,omitempty"`
	TLSRequireProxy       bool   `json:"tls_require_proxy,omitempty"`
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
	r := EffectiveConfigRecord{Schema: 1, Flavor: flavor, Mode: m.StdioForwardingMode, ModeSource: source("mcp.stdio-forwarding-mode", "MCP_STDIO_FORWARDING_MODE"), MaxConcurrentRequests: m.MaxConcurrentRequests, ConcurrencySource: source("mcp.max-concurrent-requests", "MCP_MAX_CONCURRENT_REQUESTS"), SendInitialized: m.StdioSendInitializedNotification, InitializationSource: source("mcp.stdio-send-initialized-notification", "MCP_STDIO_SEND_INITIALIZED_NOTIFICATION")}
	r.TLSMinVersion, r.TLSWarnBelow, r.TLSRequireProxy = m.TLSPolicy.MinVersion, m.TLSPolicy.WarnBelow, m.TLSPolicy.RequireTLSProxy
	if r.TLSRequireProxy {
		r.TLSGlobalSource = source("tls-min-version", "TUNNEL_CLIENT_TLS_MIN_VERSION")
	}
	if r.TLSMinVersion != 0 {
		r.TLSMinSource = source("mcp.tls-min-version", "MCP_TLS_MIN_VERSION")
		if r.TLSMinSource == "default" {
			r.TLSMinSource = r.TLSGlobalSource
		}
	}
	if r.TLSWarnBelow != 0 {
		r.TLSWarnSource = source("tls-warn-below", "TUNNEL_CLIENT_TLS_WARN_BELOW")
	}
	return r
}
func (r EffectiveConfigRecord) Canonical() ([]byte, error) {
	valid := func(s string) bool {
		switch s {
		case "default", "yaml", "profile", "environment", "cli":
			return true
		}
		return false
	}
	validVersion := func(v uint16) bool { return v == 0 || v == tls.VersionTLS12 || v == tls.VersionTLS13 }
	if !validVersion(r.TLSMinVersion) || !validVersion(r.TLSWarnBelow) ||
		(r.TLSMinVersion == 0 && r.TLSMinSource != "") || (r.TLSMinVersion != 0 && (!valid(r.TLSMinSource) || r.TLSMinSource == "default")) ||
		(r.TLSWarnBelow == 0 && r.TLSWarnSource != "") || (r.TLSWarnBelow != 0 && (!valid(r.TLSWarnSource) || r.TLSWarnSource == "default")) ||
		(!r.TLSRequireProxy && r.TLSGlobalSource != "") || (r.TLSRequireProxy && (r.TLSMinVersion == 0 || !valid(r.TLSGlobalSource) || r.TLSGlobalSource == "default")) {
		return nil, fmt.Errorf("invalid effective TLS policy record")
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
	if (tlsconfig.Policy{MinVersion: record.TLSMinVersion, WarnBelow: record.TLSWarnBelow, RequireTLSProxy: record.TLSRequireProxy}) != m.TLSPolicy {
		return fmt.Errorf("effective config TLS consumer mismatch")
	}
	if !allowed || record.Mode != m.StdioForwardingMode || record.MaxConcurrentRequests != m.MaxConcurrentRequests || record.SendInitialized != m.StdioSendInitializedNotification {
		return fmt.Errorf("effective config consumer mismatch")
	}
	return nil
}
