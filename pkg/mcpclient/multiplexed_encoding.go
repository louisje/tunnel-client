package mcpclient

import (
	"bytes"
	"encoding/json"
	"strconv"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

// Counts the SDK's non-HTML-escaped JSON string representation without copying.
func multiplexedJSONStringSize(s string) int64 {
	n := int64(2)
	for len(s) > 0 {
		c := s[0]
		if c < utf8.RuneSelf {
			s = s[1:]
			switch c {
			case '"', '\\', '\b', '\f', '\n', '\r', '\t':
				n += 2
			default:
				if c < 32 {
					n += 6
				} else {
					n++
				}
			}
			continue
		}
		r, w := utf8.DecodeRuneInString(s)
		s = s[w:]
		if r == utf8.RuneError && w == 1 {
			n += 3
		} else if r == 0x2028 || r == 0x2029 {
			n += 6
		} else {
			n += int64(w)
		}
	}
	return n
}

// Lower bound on compact raw JSON: ignore whitespace only outside strings.
// Validation and any additional escaping remain the SDK's responsibility.
func multiplexedRawSize(raw []byte) int64 {
	// A single unescaped JSON string retains every byte during compaction.
	// Use the optimized byte search for large payloads.
	if len(raw) >= 2 && raw[0] == '"' && raw[len(raw)-1] == '"' {
		inner := raw[1 : len(raw)-1]
		if bytes.IndexByte(inner, '"') < 0 && bytes.IndexByte(inner, '\\') < 0 {
			return int64(len(raw))
		}
	}
	var n int64
	quoted, escaped := false, false
	for _, c := range raw {
		if quoted {
			n++
			if escaped {
				escaped = false
			} else if c == '\\' {
				escaped = true
			} else if c == '"' {
				quoted = false
			}
		} else {
			switch c {
			case ' ', '\t', '\r', '\n':
				continue
			case '"':
				quoted = true
			}
			n++
		}
	}
	return n
}

// A lower bound, not a replacement encoder. Unknown error implementations
// are deliberately left to SDK encoding to avoid invoking Error twice.
func multiplexedResponseSizeLowerBound(resp *jsonrpc.Response, id jsonrpc.ID) int64 {
	n := int64(len(`{"jsonrpc":"2.0"}`))
	switch v := id.Raw().(type) {
	case string:
		n += int64(len(`,"id":`)) + multiplexedJSONStringSize(v)
	case int64:
		var buf [24]byte
		n += int64(len(`,"id":`) + len(strconv.AppendInt(buf[:0], v, 10)))
	}
	if len(resp.Result) > 0 {
		n += int64(len(`,"result":`)) + multiplexedRawSize(resp.Result)
	}
	if e, ok := resp.Error.(*jsonrpc.Error); ok && e != nil {
		var buf [24]byte
		n += int64(len(`,"error":{"code":,"message":}`)+len(strconv.AppendInt(buf[:0], e.Code, 10))) + multiplexedJSONStringSize(e.Message)
		if len(e.Data) > 0 {
			n += int64(len(`,"data":`)) + multiplexedRawSize(e.Data)
		}
	}
	return n
}

// ResponseExceedsEncodingLowerBound rejects only provably oversized responses.
// A nonpositive limit disables the check for unbounded transports.
func ResponseExceedsEncodingLowerBound(resp *jsonrpc.Response, limit int) bool {
	return limit > 0 && multiplexedResponseSizeLowerBound(resp, resp.ID) > int64(limit)
}

// ID size lower bound also applies to encoding/json's HTML-escaped output.
func multiplexedIDSize(id jsonrpc.ID) int64 {
	switch v := id.Raw().(type) {
	case string:
		return multiplexedJSONStringSize(v)
	case int64:
		var buf [24]byte
		return int64(len(strconv.AppendInt(buf[:0], v, 10)))
	default:
		return 4
	}
}

// Map keys are decoded strings; values retain raw JSON. HTML escaping can
// only increase this lower bound. The replacement field must already exist.
func multiplexedRewriteSize(fields map[string]json.RawMessage, field string, replacement int64) int64 {
	n := int64(2)
	for k, v := range fields {
		n += multiplexedJSONStringSize(k) + 1
		if k == field {
			n += replacement
		} else {
			n += multiplexedRawSize(v)
		}
	}
	if len(fields) > 0 {
		n += int64(len(fields) - 1)
	}
	return n
}
