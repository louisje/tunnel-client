package runtimeconfig

import (
	"encoding/json"
	"fmt"
)

// EffectiveConfigEvidence exports only the validated, allowlisted startup policy.
// It deliberately fails for legacy programmatic configs without loader provenance.
// The digest is over the exact canonical record, not this enclosing JSON object.
func (r RuntimeConfig) EffectiveConfigEvidence(m MCPConfig, flavor Flavor) ([]byte, error) {
	if r.effectiveConfigDigest == "" {
		return nil, fmt.Errorf("missing effective config authority")
	}
	if err := r.ValidateEffectiveConfig(m, flavor); err != nil {
		return nil, err
	}
	raw, err := r.EffectiveConfig.Canonical()
	if err != nil {
		return nil, err
	}
	return json.Marshal(struct {
		Record json.RawMessage `json:"record"`
		SHA256 string          `json:"sha256"`
	}{raw, r.effectiveConfigDigest})
}
