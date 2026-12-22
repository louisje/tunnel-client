package runtimecli

import (
	"bytes"
	"errors"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"testing"
)

type evidenceWriter struct {
	n   int
	err error
}

func (w evidenceWriter) Write(p []byte) (int, error) { return w.n, w.err }
func TestWriteEffectiveConfig(t *testing.T) {
	env := map[string]string{"CONTROL_PLANE_TUNNEL_ID": "tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "CONTROL_PLANE_API_KEY": "synthetic-key", "MCP_COMMAND": "echo"}
	c, err := runtimeconfig.Load(nil, runtimeconfig.FlavorRuntime, func(k string) (string, bool) { v, ok := env[k]; return v, ok })
	if err != nil {
		t.Fatal(err)
	}
	var b bytes.Buffer
	if err = WriteEffectiveConfig(&b, c.Runtime, c.MCP, runtimeconfig.FlavorRuntime); err != nil || !bytes.HasSuffix(b.Bytes(), []byte("\n")) {
		t.Fatal(err)
	}
	for _, w := range []evidenceWriter{{0, nil}, {0, errors.New("secret writer error")}} {
		if e := WriteEffectiveConfig(w, c.Runtime, c.MCP, runtimeconfig.FlavorRuntime); e == nil || e.Error() != "effective config output failed" {
			t.Fatal(e)
		}
	}
	b.Reset()
	c.MCP.MaxConcurrentRequests++
	if e := WriteEffectiveConfig(&b, c.Runtime, c.MCP, runtimeconfig.FlavorRuntime); e == nil || b.Len() != 0 {
		t.Fatal("failed authority wrote output")
	}
}
