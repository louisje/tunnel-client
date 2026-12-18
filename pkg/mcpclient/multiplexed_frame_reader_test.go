package mcpclient

import (
	"github.com/stretchr/testify/require"
	"io"
	"strings"
	"testing"
)

func TestMultiplexedFrameReader(t *testing.T) {
	r := &multiplexedFrameReader{reader: strings.NewReader("1234\n12345\nnext\n"), limit: 4}
	b := make([]byte, 2)
	var out []byte
	for {
		n, e := r.Read(b)
		out = append(out, b[:n]...)
		if e != nil {
			require.ErrorContains(t, e, "frame exceeds")
			break
		}
	}
	require.Equal(t, "1234\n1234", string(out))
	n, e := r.Read(b)
	require.Zero(t, n)
	require.ErrorContains(t, e, "frame exceeds")
	good := &multiplexedFrameReader{reader: strings.NewReader("1234\n12\n"), limit: 4}
	data, e := io.ReadAll(good)
	require.NoError(t, e)
	require.Equal(t, "1234\n12\n", string(data))
}
