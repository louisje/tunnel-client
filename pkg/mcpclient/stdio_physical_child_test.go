package mcpclient

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

func TestPhysicalCloseTrackerRetainsTimedOutAttempt(t *testing.T) {
	var tracker physicalCloseTracker
	entered := make(chan struct{})
	release := make(chan struct{})
	var calls atomic.Int32
	closeFn := func() error {
		calls.Add(1)
		close(entered)
		<-release
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	err := tracker.close(ctx, closeFn)
	cancel()
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("first close should time out while retaining the attempt: %v", err)
	}
	<-entered
	ctx, cancel = context.WithTimeout(context.Background(), 20*time.Millisecond)
	err = tracker.close(ctx, closeFn)
	cancel()
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("second caller should join the in-flight attempt: %v", err)
	}
	if got := calls.Load(); got != 1 {
		t.Fatalf("timed-out cleanup was started %d times; want one owner", got)
	}
	close(release)
	ctx, cancel = context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if err := tracker.close(ctx, closeFn); err != nil {
		t.Fatalf("joining completed cleanup failed: %v", err)
	}
	if got := calls.Load(); got != 1 {
		t.Fatalf("completed cleanup was repeated %d times; want one owner", got)
	}
}

func TestPhysicalCloseTrackerRetriesOnlyAfterFailedAttemptCompletes(t *testing.T) {
	var tracker physicalCloseTracker
	var calls atomic.Int32
	closeFn := func() error {
		if calls.Add(1) == 1 {
			return errors.New("synthetic close failure")
		}
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if err := tracker.close(ctx, closeFn); err == nil {
		t.Fatal("first cleanup failure was hidden")
	}
	if err := tracker.close(ctx, closeFn); err != nil {
		t.Fatalf("retry after completed failure did not clean up: %v", err)
	}
	if got := calls.Load(); got != 2 {
		t.Fatalf("cleanup calls=%d; want exactly one retry", got)
	}
}
