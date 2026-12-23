package mcpclient

import (
	"context"
	"errors"
	"fmt"
	"testing"
)

func TestLocalExecutionTrackerRecovery(t *testing.T) {
	tr, _ := NewLocalExecutionTracker(1)
	status := "running"
	calls := 0
	poll := func(_ context.Context, id string) (string, error) {
		calls++
		if id != "a" {
			t.Fatal("wrong execution")
		}
		return status, nil
	}
	if err := tr.Bind(1, "chat-a", "a", poll); err != nil {
		t.Fatal(err)
	}
	if _, _, err := tr.Poll(context.Background(), 1, "chat-b", "a"); err == nil || calls != 0 {
		t.Fatal("cross conversation poll")
	}
	if _, ok, err := tr.Poll(context.Background(), 1, "chat-a", "a"); ok || err != nil {
		t.Fatal("running resolved")
	}
	// Lost notification: poll the original bound endpoint.
	tr.Disconnect(1)
	status = "cancelled"
	n, ok, err := tr.Poll(context.Background(), 1, "chat-a", "a")
	if err != nil || !ok || n.Status != "cancelled" {
		t.Fatal("fallback failed")
	}
	if _, ok, err = tr.Poll(context.Background(), 1, "chat-a", "a"); ok || err != nil {
		t.Fatal("duplicate poll")
	}
	if err = tr.Bind(1, "chat-a", "b", poll); err == nil {
		t.Fatal("disconnected bind")
	}
	if err = tr.Advance(2); err != nil {
		t.Fatal(err)
	}
	if _, _, err = tr.Poll(context.Background(), 1, "chat-a", "a"); err == nil {
		t.Fatal("old generation poll")
	}
	tr.Close()
	if tr.Advance(3) == nil {
		t.Fatal("closed tracker reopened")
	}
}
func TestLocalExecutionTrackerPollNotificationRace(t *testing.T) {
	tr, _ := NewLocalExecutionTracker(1)
	started, release := make(chan struct{}), make(chan struct{})
	_ = tr.Bind(1, "chat", "a", func(context.Context, string) (string, error) { close(started); <-release; return "completed", nil })
	result := make(chan bool, 1)
	go func() { _, ok, _ := tr.Poll(context.Background(), 1, "chat", "a"); result <- ok }()
	<-started
	if !tr.Receiver().Receive(1, noticeJSON(1, "chat", "a", "completed")) {
		t.Fatal("notice rejected")
	}
	if got := tr.Drain(); len(got) != 1 {
		t.Fatal("missing notice")
	}
	close(release)
	if <-result {
		t.Fatal("duplicate poll resolution")
	}
}
func TestLocalExecutionTrackerGenerationDuringPoll(t *testing.T) {
	tr, _ := NewLocalExecutionTracker(1)
	started, release := make(chan struct{}), make(chan struct{})
	_ = tr.Bind(1, "chat", "a", func(context.Context, string) (string, error) { close(started); <-release; return "completed", nil })
	result := make(chan error, 1)
	go func() { _, _, err := tr.Poll(context.Background(), 1, "chat", "a"); result <- err }()
	<-started
	if err := tr.Advance(2); err != nil {
		t.Fatal(err)
	}
	close(release)
	if <-result == nil {
		t.Fatal("stale result accepted")
	}
	if err := tr.Bind(2, "new", "a", func(context.Context, string) (string, error) { return "", errors.New("offline") }); err != nil {
		t.Fatal(err)
	}
	if _, ok, err := tr.Poll(context.Background(), 2, "new", "a"); ok || err == nil {
		t.Fatal("poll failure resolved")
	}
}

func TestLocalExecutionTrackerBackpressure(t *testing.T) {
	tr, _ := NewLocalExecutionTracker(1)
	for i := 0; i <= receiverQueueLimit; i++ {
		id := fmt.Sprint(i)
		if err := tr.Bind(1, "chat", id, func(context.Context, string) (string, error) { return "completed", nil }); err != nil {
			t.Fatal(err)
		}
		accepted := tr.Receiver().Receive(1, noticeJSON(1, "chat", id, "completed"))
		if accepted != (i < receiverQueueLimit) {
			t.Fatal("queue bound")
		}
	}
	id := fmt.Sprint(receiverQueueLimit)
	n, ok, err := tr.Poll(context.Background(), 1, "chat", id)
	if err != nil || !ok || n.Execution != id {
		t.Fatal("overflow fallback")
	}
	if len(tr.Drain()) != receiverQueueLimit {
		t.Fatal("queued notices lost")
	}
	if !tr.Receiver().Receive(1, noticeJSON(1, "chat", id, "completed")) || len(tr.Drain()) != 0 {
		t.Fatal("late duplicate resolved")
	}
}
func TestLocalExecutionTrackerShutdownDuringPoll(t *testing.T) {
	tr, _ := NewLocalExecutionTracker(1)
	started, release := make(chan struct{}), make(chan struct{})
	_ = tr.Bind(1, "chat", "a", func(context.Context, string) (string, error) { close(started); <-release; return "completed", nil })
	result := make(chan error, 1)
	go func() { _, _, err := tr.Poll(context.Background(), 1, "chat", "a"); result <- err }()
	<-started
	if _, _, err := tr.Poll(context.Background(), 1, "chat", "a"); err == nil {
		t.Fatal("concurrent poll accepted")
	}
	tr.Close()
	close(release)
	if <-result == nil {
		t.Fatal("shutdown accepted stale result")
	}
}
