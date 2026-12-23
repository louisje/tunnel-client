package mcpclient

import (
	"context"
	"encoding/json"
	"fmt"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"sync"
	"testing"
	"time"
)

func noticeJSON(g uint64, c, e, s string) json.RawMessage {
	b, _ := json.Marshal(ExecutionNotice{Conversation: c, Execution: e, Generation: g, Status: s})
	return b
}
func TestExecutionReceiverIsolationAndFencing(t *testing.T) {
	r, err := NewExecutionReceiver(1)
	if err != nil {
		t.Fatal(err)
	}
	if err = r.Bind(1, "chat-a", "exec-a"); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		g uint64
		p json.RawMessage
	}{
		{2, noticeJSON(1, "chat-a", "exec-a", "completed")},
		{1, noticeJSON(1, "chat-b", "exec-a", "completed")},
		{1, noticeJSON(2, "chat-a", "exec-a", "completed")},
		{1, noticeJSON(1, "chat-a", "unknown", "completed")},
		{1, noticeJSON(1, "chat-a", "exec-a", "running")},
		{1, []byte(`{"conversation":"chat-a","execution":"exec-a","generation":1,"status":"completed","status":"failed"}`)},
		{1, []byte(`{"conversation":"chat-a","execution":"exec-a","generation":1,"status":"completed","extra":true}`)},
	} {
		if r.Receive(tc.g, tc.p) {
			t.Fatal("accepted invalid notice")
		}
	}
	p := noticeJSON(1, "chat-a", "exec-a", "completed")
	if !r.Receive(1, p) || r.Receive(1, p) {
		t.Fatal("deduplication failed")
	}
	if err = r.Advance(2); err != nil {
		t.Fatal(err)
	}
	if _, ok := r.Pop(); ok {
		t.Fatal("old queue survived")
	}
	if r.Advance(1) == nil || r.Receive(1, p) {
		t.Fatal("stale generation accepted")
	}
	if err = r.Bind(2, "chat-b", "exec-a"); err != nil {
		t.Fatal(err)
	}
	if r.Receive(1, noticeJSON(2, "chat-b", "exec-a", "completed")) {
		t.Fatal("old router accepted new generation")
	}
	if !r.Receive(2, noticeJSON(2, "chat-b", "exec-a", "failed")) {
		t.Fatal("replacement rejected")
	}
}
func TestExecutionReceiverCapacityAndRelease(t *testing.T) {
	r, _ := NewExecutionReceiver(3)
	for i := 0; i <= receiverQueueLimit; i++ {
		id := fmt.Sprint(i)
		if err := r.Bind(3, "chat", id); err != nil {
			t.Fatal(err)
		}
		got := r.Receive(3, noticeJSON(3, "chat", id, "completed"))
		if got != (i < receiverQueueLimit) {
			t.Fatal("queue bound")
		}
	}
	r.Release(3, "wrong", "0")
	if _, ok := r.Pop(); !ok {
		t.Fatal("missing queued notice")
	}
	if !r.Receive(3, noticeJSON(3, "chat", fmt.Sprint(receiverQueueLimit), "completed")) {
		t.Fatal("retry failed")
	}
	r.Release(3, "chat", "1")
	if err := r.Bind(3, "new", "1"); err == nil {
		t.Fatal("retired ID reused")
	}
	for {
		n, ok := r.Pop()
		if !ok {
			break
		}
		if n.Execution == "1" {
			t.Fatal("released notice retained")
		}
	}
}
func TestExecutionReceiverConcurrentDuplicate(t *testing.T) {
	r, _ := NewExecutionReceiver(1)
	_ = r.Bind(1, "chat", "exec")
	var wg sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); r.Receive(1, noticeJSON(1, "chat", "exec", "completed")) }()
	}
	wg.Wait()
	if _, ok := r.Pop(); !ok {
		t.Fatal("missing notice")
	}
	if _, ok := r.Pop(); ok {
		t.Fatal("duplicate notice")
	}
}
func TestExecutionReceiverRouterOptIn(t *testing.T) {
	receiver, _ := NewExecutionReceiver(5)
	_ = receiver.Bind(5, "chat", "exec")
	r := &multiplexedRouter{executionReceiver: receiver, executionGeneration: 5, budget: newMultiplexedMemoryBudget(multiplexedMemoryBudgetBytes)}
	r.routeNotification(&jsonrpc.Request{Method: executionNotificationMethod, Params: noticeJSON(5, "chat", "exec", "completed")})
	if n, ok := receiver.Pop(); !ok || n.Execution != "exec" {
		t.Fatal("router did not deliver")
	}
	r.executionGeneration = 4
	r.routeNotification(&jsonrpc.Request{Method: executionNotificationMethod, Params: noticeJSON(5, "chat", "exec", "completed")})
	if _, ok := receiver.Pop(); ok {
		t.Fatal("stale router delivered")
	}
}

func TestExecutionReceiverDisconnect(t *testing.T) {
	r, _ := NewExecutionReceiver(1)
	_ = r.Bind(1, "chat", "exec")
	r.Disconnect(1)
	if r.Receive(1, noticeJSON(1, "chat", "exec", "completed")) || r.Bind(1, "chat", "other") == nil {
		t.Fatal("disconnected generation accepted")
	}
	if err := r.Advance(2); err != nil {
		t.Fatal(err)
	}
	r.Disconnect(1)
	if err := r.Bind(2, "chat", "exec"); err != nil {
		t.Fatal(err)
	}
	if !r.Receive(2, noticeJSON(2, "chat", "exec", "completed")) {
		t.Fatal("replacement rejected")
	}
}

func TestExecutionReceiverTransportLifecycle(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	a, b := mcp.NewInMemoryTransports()
	conn, err := a.Connect(ctx)
	if err != nil {
		t.Fatal(err)
	}
	peer, err := b.Connect(ctx)
	if err != nil {
		t.Fatal(err)
	}
	receiver, _ := NewExecutionReceiver(11)
	if err = receiver.Bind(11, "chat", "exec"); err != nil {
		t.Fatal(err)
	}
	r := newConfiguredMultiplexedRouter(ctx, conn, 2, func(r *multiplexedRouter) {
		r.executionReceiver = receiver
		r.executionGeneration = 11
	})
	defer r.Close()
	if err = peer.Write(ctx, &jsonrpc.Request{Method: executionNotificationMethod, Params: noticeJSON(11, "chat", "exec", "completed")}); err != nil {
		t.Fatal(err)
	}
	for {
		if n, ok := receiver.Pop(); ok {
			if n.Execution != "exec" {
				t.Fatal("wrong execution")
			}
			break
		}
		select {
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		case <-time.After(time.Millisecond):
		}
	}
	if err = peer.Close(); err != nil {
		t.Fatal(err)
	}
	select {
	case <-r.done:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	if receiver.Bind(11, "chat", "late") == nil {
		t.Fatal("disconnected receiver still active")
	}
	if err = receiver.Advance(12); err != nil {
		t.Fatal(err)
	}
	if err = receiver.Bind(12, "chat", "new"); err != nil {
		t.Fatal(err)
	}
}

func TestExecutionReceiverSharedBudgetLifetime(t *testing.T) {
	r, _ := NewExecutionReceiver(1)
	for _, id := range []string{"a", "b", "c"} {
		if err := r.Bind(1, "chat", id); err != nil {
			t.Fatal(err)
		}
	}
	p := noticeJSON(1, "chat", "a", "completed")
	budget := newMultiplexedMemoryBudget(int64(len(p)))
	if !r.receive(1, p, budget) {
		t.Fatal("first notice rejected")
	}
	if used, _, _ := budget.snapshot(); used != int64(len(p)) {
		t.Fatal("lease missing")
	}
	if r.receive(1, noticeJSON(1, "chat", "b", "completed"), budget) {
		t.Fatal("budget exceeded")
	}
	if _, ok := r.Pop(); !ok {
		t.Fatal("missing notice")
	}
	if used, _, _ := budget.snapshot(); used != 0 {
		t.Fatal("pop leaked lease")
	}
	if !r.receive(1, noticeJSON(1, "chat", "b", "completed"), budget) {
		t.Fatal("retry rejected")
	}
	r.Release(1, "chat", "b")
	if used, _, _ := budget.snapshot(); used != 0 {
		t.Fatal("release leaked lease")
	}
	if !r.receive(1, noticeJSON(1, "chat", "c", "completed"), budget) {
		t.Fatal("third notice rejected")
	}
	r.Disconnect(1)
	if used, _, _ := budget.snapshot(); used != 0 {
		t.Fatal("disconnect leaked lease")
	}
}
