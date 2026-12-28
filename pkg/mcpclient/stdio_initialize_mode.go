package mcpclient

import (
	"encoding/json"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

const stdioModeMetaKey = "terminal-toolkit/stdioForwardingMode"

// withStdioInitializeMode annotates only the physical initialize. Preserve all
// other metadata and leave malformed messages untouched.
func withStdioInitializeMode(msg jsonrpc.Message, mode string) jsonrpc.Message {
	req, ok := msg.(*jsonrpc.Request)
	if !ok || req == nil || req.Method != "initialize" || (mode != "serialized" && mode != "multiplexed") {
		return msg
	}
	obj, ok := initializeIdentityObject(req.Params)
	if !ok {
		return msg
	}
	meta := map[string]json.RawMessage{}
	if raw, exists := obj["_meta"]; exists {
		meta, ok = initializeIdentityObject(raw)
		if !ok {
			return msg
		}
	}
	hint, err := json.Marshal(mode)
	if err != nil {
		return msg
	}
	meta[stdioModeMetaKey] = hint
	encoded, err := json.Marshal(meta)
	if err != nil {
		return msg
	}
	obj["_meta"] = encoded
	encoded, err = json.Marshal(obj)
	if err != nil {
		return msg
	}
	copied := *req
	copied.Params = encoded
	return &copied
}
