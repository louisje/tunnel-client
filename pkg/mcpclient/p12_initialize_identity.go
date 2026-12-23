package mcpclient

import (
	"bytes"
	"encoding/json"
	"errors"
)

// ErrMultiplexedInitializeConflict identifies a rejected repeated initialization.
var ErrMultiplexedInitializeConflict = errors.New("initialize already started")

// Only the per-request deadline hint is excluded. All other metadata remains
// part of the identity. Bound temporary decoding and reject ambiguous objects.
func sameInitializeIdentity(a, b []byte) bool {
	if bytes.Equal(a, b) {
		return true
	}
	const limit = 64 * 1024
	if len(a) > limit || len(b) > limit {
		return false
	}
	normalize := func(raw []byte) ([]byte, bool) {
		obj, ok := initializeIdentityObject(raw)
		if !ok {
			return nil, false
		}
		if v, exists := obj["_meta"]; exists {
			meta, ok := initializeIdentityObject(v)
			if !ok {
				return nil, false
			}
			delete(meta, "terminal-toolkit/responseDeadline")
			if len(meta) == 0 {
				delete(obj, "_meta")
			} else {
				v, e := json.Marshal(meta)
				if e != nil {
					return nil, false
				}
				obj["_meta"] = v
			}
		}
		v, e := json.Marshal(obj)
		return v, e == nil
	}
	x, ok := normalize(a)
	if !ok {
		return false
	}
	y, ok := normalize(b)
	return ok && bytes.Equal(x, y)
}

func initializeIdentityObject(raw []byte) (map[string]json.RawMessage, bool) {
	d := json.NewDecoder(bytes.NewReader(raw))
	tok, e := d.Token()
	if e != nil || tok != json.Delim('{') {
		return nil, false
	}
	m := map[string]json.RawMessage{}
	for d.More() {
		tok, e := d.Token()
		k, ok := tok.(string)
		if e != nil || !ok {
			return nil, false
		}
		if _, ok = m[k]; ok {
			return nil, false
		}
		var v json.RawMessage
		if d.Decode(&v) != nil {
			return nil, false
		}
		m[k] = v
	}
	tok, e = d.Token()
	if e != nil || tok != json.Delim('}') || !json.Valid(raw) {
		return nil, false
	}
	return m, true
}

// samePhysicalInitialize compares the parameters that bind the physical
// protocol session. ClientInfo and capabilities describe the logical caller;
// the STDIO child remains initialized with its original negotiation.
func samePhysicalInitialize(a, b []byte) bool {
	if sameInitializeIdentity(a, b) {
		return true
	}
	const limit = 64 * 1024
	if len(a) > limit || len(b) > limit {
		return false
	}
	physicalParams := func(raw []byte) ([]byte, bool) {
		obj, ok := initializeIdentityObject(raw)
		if !ok {
			return nil, false
		}
		// Only accept well-formed client descriptions when excluding them.
		for _, key := range []string{"clientInfo", "capabilities"} {
			value, exists := obj[key]
			if !exists {
				return nil, false
			}
			if _, ok := initializeIdentityObject(value); !ok {
				return nil, false
			}
			delete(obj, key)
		}
		version, ok := obj["protocolVersion"]
		var v string
		if !ok || json.Unmarshal(version, &v) != nil || v == "" {
			return nil, false
		}
		encoded, err := json.Marshal(obj)
		return encoded, err == nil
	}
	x, ok := physicalParams(a)
	if !ok {
		return false
	}
	y, ok := physicalParams(b)
	return ok && sameInitializeIdentity(x, y)
}
