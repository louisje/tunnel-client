package main

// Real Go MCP SDK client against the local Node wire fixture. The transport
// observer is local-only and does not forward notices to a hosted dispatcher.
import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/openai/tunnel-client/pkg/mcpclient"
)

type observedTransport struct {
	command    *mcp.CommandTransport
	tracker    *mcpclient.LocalExecutionTracker
	generation uint64
	signals    chan struct{}
}

func (t *observedTransport) Connect(ctx context.Context) (mcp.Connection, error) {
	c, err := t.command.Connect(ctx)
	if err != nil {
		return nil, err
	}
	return &observedConnection{Connection: c, t: t}, nil
}

type observedConnection struct {
	mcp.Connection
	t *observedTransport
}

func (c *observedConnection) Read(ctx context.Context) (jsonrpc.Message, error) {
	m, err := c.Connection.Read(ctx)
	if err != nil {
		c.t.tracker.Disconnect(c.t.generation)
		return nil, err
	}
	if n, ok := m.(*jsonrpc.Request); ok && !n.ID.IsValid() && n.Method == "notifications/terminal-toolkit/execution" {
		if c.t.tracker.Receiver().Receive(c.t.generation, n.Params) {
			select {
			case c.t.signals <- struct{}{}:
			default:
			}
		}
	}
	return m, nil
}
func (c *observedConnection) Close() error {
	c.t.tracker.Disconnect(c.t.generation)
	return c.Connection.Close()
}
func call(ctx context.Context, s *mcp.ClientSession, name string, args any, out any) error {
	r, err := s.CallTool(ctx, &mcp.CallToolParams{Name: name, Arguments: args})
	if err != nil {
		return err
	}
	if r.IsError || len(r.Content) != 1 {
		return errors.New("tool failed")
	}
	text, ok := r.Content[0].(*mcp.TextContent)
	if !ok {
		return errors.New("unexpected content")
	}
	return json.Unmarshal([]byte(text.Text), out)
}
func run(root string) error {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	tr, _ := mcpclient.NewLocalExecutionTracker(1)
	defer tr.Close()
	client := mcp.NewClient(&mcp.Implementation{Name: "m6-local-probe", Version: "1"}, nil)
	connect := func(g uint64) (*mcp.ClientSession, chan struct{}, error) {
		cmd := exec.Command("node", "--experimental-transform-types", "--import", filepath.Join(root, "test/ts-local-loader.mjs"), filepath.Join(root, "test/fixtures/m6-session-server.ts"), fmt.Sprint(g))
		cmd.Dir = root
		cmd.Stderr = os.Stderr
		signals := make(chan struct{}, 64)
		transport := &observedTransport{command: &mcp.CommandTransport{Command: cmd}, tracker: tr, generation: g, signals: signals}
		s, err := client.Connect(ctx, transport, nil)
		return s, signals, err
	}
	session, signals, err := connect(1)
	if err != nil {
		return err
	}
	defer func() {
		if session != nil {
			_ = session.Close()
		}
	}()
	start := func(s *mcp.ClientSession, g uint64, chat string, cancel, drop bool) (string, error) {
		var started struct {
			ID string `json:"executionId"`
		}
		if err := call(ctx, s, "fixtureStart", map[string]any{"conversation": chat, "cancel": cancel}, &started); err != nil {
			return "", err
		}
		poll := func(ctx context.Context, id string) (string, error) {
			var info struct {
				ID     string `json:"executionId"`
				Status string `json:"status"`
			}
			err := call(ctx, s, "getExecution", map[string]any{"executionId": id}, &info)
			if err != nil {
				return "", err
			}
			if info.ID != id {
				return "", errors.New("poll identity mismatch")
			}
			return info.Status, nil
		}
		if err := tr.Bind(g, chat, started.ID, poll); err != nil {
			return "", err
		}
		var armed struct{}
		err := call(ctx, s, "fixtureArm", map[string]any{"executionId": started.ID, "cancel": cancel, "drop": drop}, &armed)
		return started.ID, err
	}
	id, err := start(session, 1, "chat-a", false, false)
	if err != nil {
		return err
	}
	select {
	case <-signals:
	case <-ctx.Done():
		return ctx.Err()
	}
	notices := tr.Drain()
	if len(notices) != 1 || notices[0].Execution != id || notices[0].Conversation != "chat-a" || notices[0].Status != "completed" {
		return fmt.Errorf("bad notice: %v", notices)
	}
	id, err = start(session, 1, "chat-b", true, true)
	if err != nil {
		return err
	}
	if _, _, err = tr.Poll(ctx, 1, "chat-a", id); err == nil {
		return errors.New("cross-chat poll accepted")
	}
	n, ok, err := tr.Poll(ctx, 1, "chat-b", id)
	if err != nil || !ok || n.Status != "cancelled" {
		return fmt.Errorf("poll fallback: %v %v", n, err)
	}
	if _, ok, err = tr.Poll(ctx, 1, "chat-b", id); ok || err != nil {
		return errors.New("duplicate poll")
	}
	if err = session.Close(); err != nil {
		return err
	}
	session = nil
	tr.Disconnect(1)
	if err = tr.Advance(2); err != nil {
		return err
	}
	session, signals, err = connect(2)
	if err != nil {
		return err
	}
	if _, _, err = tr.Poll(ctx, 1, "chat-b", id); err == nil {
		return errors.New("stale poll accepted")
	}
	id, err = start(session, 2, "chat-b", true, false)
	if err != nil {
		return err
	}
	select {
	case <-signals:
	case <-ctx.Done():
		return ctx.Err()
	}
	notices = tr.Drain()
	if len(notices) != 1 || notices[0].Execution != id || notices[0].Generation != 2 || notices[0].Status != "cancelled" {
		return fmt.Errorf("replacement notice: %v", notices)
	}
	if err = session.Close(); err != nil {
		return err
	}
	session = nil
	fmt.Println("PASS: real Go MCP SDK sessions, Node child execution, notification, lost-event polling, cancellation, reconnect and generation fencing")
	return nil
}
func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: m6sessionprobe terminal-toolkit-root")
		os.Exit(2)
	}
	if err := run(os.Args[1]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
