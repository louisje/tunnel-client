package mcpclient

import (
	"errors"
	"io"
)

// Counts STDIO frames before SDK decoding, including embedded newlines in
// composite JSON values. An oversized
// frame is terminal; never expose its suffix as a new message.
type multiplexedFrameReader struct {
	reader          io.Reader
	limit, count    int
	failed          bool
	depth           int
	quoted, escaped bool
}

func (r *multiplexedFrameReader) Read(p []byte) (int, error) {
	if r.failed {
		return 0, errors.New("multiplexed stdio frame exceeds size limit")
	}
	n, e := r.reader.Read(p)
	for i, b := range p[:n] {
		if b == '\n' && r.depth == 0 && !r.quoted {
			r.count = 0
			continue
		}
		if r.count == r.limit {
			r.failed = true
			return i, errors.New("multiplexed stdio frame exceeds size limit")
		}
		r.count++
		// Lexical tracking only; SDK remains responsible for JSON validation.
		if r.quoted {
			if r.escaped {
				r.escaped = false
			} else if b == '\\' {
				r.escaped = true
			} else if b == '"' {
				r.quoted = false
			}
		} else {
			switch b {
			case '"':
				r.quoted = true
			case '{', '[':
				r.depth++
			case '}', ']':
				if r.depth > 0 {
					r.depth--
				}
			}
		}
	}
	return n, e
}
func (r *multiplexedFrameReader) Close() error {
	if c, ok := r.reader.(io.Closer); ok {
		return c.Close()
	}
	return nil
}
