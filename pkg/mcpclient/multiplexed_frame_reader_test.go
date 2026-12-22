package mcpclient

import (
	"context"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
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

func TestMultiplexedFrameReaderComposite(t *testing.T) {
	for _, size := range []int{1, 2, 7, 128} {
		for _, frame := range []string{"{\n\"x\": [\n1,2\n]\n}", "[\n{},\n{}\n]", `{"x":"\\\"{[}]", "y":{}}`} {
			for _, delta := range []int{-1, 0, 1} {
				r := &multiplexedFrameReader{reader: strings.NewReader(frame + "\n{}\n"), limit: len(frame) + delta}
				var out strings.Builder
				buf := make([]byte, size)
				for {
					n, e := r.Read(buf)
					out.Write(buf[:n])
					if e != nil {
						if delta < 0 {
							require.ErrorContains(t, e, "frame exceeds")
							require.Equal(t, frame[:len(frame)-1], out.String())
							n, e = r.Read(buf)
							require.Zero(t, n)
							require.Error(t, e)
						} else {
							require.ErrorIs(t, e, io.EOF)
							require.Equal(t, frame+"\n{}\n", out.String())
						}
						break
					}
				}
			}
		}
	}
}

func TestMultiplexedFrameReaderSDK(t *testing.T) {
	ctx := context.Background()
	first := `{"jsonrpc":"2.0","id":"a","result":{}}`
	multi := "{\n\"jsonrpc\":\"2.0\",\n\"id\":\"b\",\n\"result\":{\"value\":\"" + strings.Repeat("x", 64) + "\"}\n}"
	for _, bounded := range []bool{true, false} {
		var reader io.Reader = strings.NewReader(first + "\n" + multi + "\n" + first + "\n")
		if bounded {
			reader = &multiplexedFrameReader{reader: reader, limit: len(multi) - 1}
		}
		c, e := (&mcp.IOTransport{Reader: io.NopCloser(reader), Writer: frameDiscardWriter{}}).Connect(ctx)
		require.NoError(t, e)
		msg, e := c.Read(ctx)
		require.NoError(t, e)
		require.Equal(t, "a", msg.(*jsonrpc.Response).ID.Raw())
		msg, e = c.Read(ctx)
		if bounded {
			require.ErrorContains(t, e, "frame exceeds")
			require.Nil(t, msg)
		} else {
			require.NoError(t, e)
			require.Equal(t, "b", msg.(*jsonrpc.Response).ID.Raw())
			msg, e = c.Read(ctx)
			require.NoError(t, e)
			require.Equal(t, "a", msg.(*jsonrpc.Response).ID.Raw())
		}
		require.NoError(t, c.Close())
	}
}

func TestMultiplexedFrameReaderSDKBatch(t *testing.T) {
	ctx := context.Background()
	batch := "[\n{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{}},\n{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{}}\n]"
	for _, delta := range []int{-1, 0, 1} {
		r := &multiplexedFrameReader{reader: strings.NewReader(batch + "\n"), limit: len(batch) + delta}
		c, e := (&mcp.IOTransport{Reader: r, Writer: frameDiscardWriter{}}).Connect(ctx)
		require.NoError(t, e)
		msg, e := c.Read(ctx)
		if delta < 0 {
			require.ErrorContains(t, e, "frame exceeds")
			require.Nil(t, msg)
		} else {
			require.NoError(t, e)
			require.EqualValues(t, 1, msg.(*jsonrpc.Response).ID.Raw())
			msg, e = c.Read(ctx)
			require.NoError(t, e)
			require.EqualValues(t, 2, msg.(*jsonrpc.Response).ID.Raw())
		}
		require.NoError(t, c.Close())
	}
}

type frameDiscardWriter struct{}

func (frameDiscardWriter) Write(p []byte) (int, error) { return len(p), nil }
func (frameDiscardWriter) Close() error                { return nil }

func TestMultiplexedUnsupportedChildBatchRetirement(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	batch := `[{"jsonrpc":"2.0","id":"child","method":"sampling/createMessage"},{"jsonrpc":"2.0","method":"notifications/terminal-toolkit/test"}]`
	c, e := (&mcp.IOTransport{Reader: &multiplexedFrameReader{reader: strings.NewReader(batch + "\n"), limit: len(batch)}, Writer: frameDiscardWriter{}}).Connect(ctx)
	require.NoError(t, e)
	r := newMultiplexedRouter(ctx, c, 2)
	defer r.Close()
	<-r.done
	require.True(t, r.retired.Load())
	require.ErrorContains(t, r.terminal, "unsupported child request")
	require.Zero(t, r.idleReceived)
}
