package mcpclient

import (
	"errors"
	"io"
)

// Counts newline-delimited STDIO frames before SDK decoding. An oversized
// frame is terminal; never expose its suffix as a new message.
type multiplexedFrameReader struct {
	reader       io.Reader
	limit, count int
	failed       bool
}

func (r *multiplexedFrameReader) Read(p []byte) (int, error) {
	if r.failed {
		return 0, errors.New("multiplexed stdio frame exceeds size limit")
	}
	n, e := r.reader.Read(p)
	for i, b := range p[:n] {
		if b == '\n' {
			r.count = 0
			continue
		}
		if r.count == r.limit {
			r.failed = true
			return i, errors.New("multiplexed stdio frame exceeds size limit")
		}
		r.count++
	}
	return n, e
}
func (r *multiplexedFrameReader) Close() error {
	if c, ok := r.reader.(io.Closer); ok {
		return c.Close()
	}
	return nil
}
