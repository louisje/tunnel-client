//go:build windows

package mcpclient

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"

	"golang.org/x/sys/windows"
)

func TestOwnerFixtureProcess(t *testing.T) {
	switch os.Getenv("PP2B_MODE") {
	case "":
		return
	case "descendant":
		fmt.Fprintln(os.Stdout, "DESCENDANT_READY")
		fmt.Fprintln(os.Stderr, "DESCENDANT_STDERR_READY")
		if path := os.Getenv("PP2B_READY"); path != "" {
			if err := os.WriteFile(path, []byte("ready"), 0600); err != nil {
				os.Exit(86)
			}
		}
		for {
			time.Sleep(time.Second)
		}
	case "parent":
		child := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
		child.Env = fixtureEnv("descendant", nil)
		child.Stdout, child.Stderr = os.Stdout, os.Stderr
		if err := child.Start(); err != nil {
			os.Exit(81)
		}
		fmt.Fprintf(os.Stdout, "DESCENDANT_PID=%d\n", child.Process.Pid)
		deadline := time.Now().Add(5 * time.Second)
		for {
			if _, err := os.Stat(os.Getenv("PP2B_READY")); err == nil {
				break
			}
			if time.Now().After(deadline) {
				os.Exit(87)
			}
			time.Sleep(time.Millisecond)
		}
		return
	case "input":
		data, err := io.ReadAll(os.Stdin)
		if err != nil {
			os.Exit(82)
		}
		cwd, err := os.Getwd()
		if err != nil {
			os.Exit(83)
		}
		pseudo := false
		for _, entry := range os.Environ() {
			if strings.HasPrefix(strings.ToUpper(entry), "=Z:=") {
				pseudo = true
			}
		}
		fmt.Fprintln(os.Stderr, "INPUT_FIXTURE_STDERR")
		fmt.Fprintf(os.Stdout, "INPUT_SHA=%x\nCWD=%s\nVALUE=%s\nPSEUDO=%t\n", sha256.Sum256(data), cwd, os.Getenv("PP2B_VALUE"), pseudo)
	case "exit":
		code, err := strconv.Atoi(os.Getenv("PP2B_EXIT"))
		if err != nil {
			os.Exit(84)
		}
		os.Exit(code)
	case "marker":
		if err := os.WriteFile(os.Getenv("PP2B_MARKER"), []byte("ran"), 0600); err != nil {
			os.Exit(85)
		}
	}
}

func fixtureEnv(mode string, extra map[string]string) []string {
	env := make([]string, 0, len(os.Environ())+len(extra)+1)
	for _, entry := range os.Environ() {
		upper := strings.ToUpper(entry)
		if strings.HasPrefix(upper, "PP2B_MODE=") || strings.HasPrefix(upper, "PP2B_VALUE=") ||
			strings.HasPrefix(upper, "PP2B_EXIT=") || strings.HasPrefix(upper, "PP2B_MARKER=") ||
			strings.HasPrefix(upper, "=Z:=") {
			continue
		}
		env = append(env, entry)
	}
	env = append(env, "PP2B_MODE="+mode)
	for k, v := range extra {
		env = append(env, k+"="+v)
	}
	return env
}

type drainResult struct {
	data []byte
	err  error
}

func startDrain(f *os.File) <-chan drainResult {
	result := make(chan drainResult, 1)
	go func() { b, err := io.ReadAll(f); result <- drainResult{data: b, err: err} }()
	return result
}
func takeDrain(t *testing.T, ch <-chan drainResult) []byte {
	t.Helper()
	select {
	case r := <-ch:
		if r.err != nil {
			t.Fatal(r.err)
		}
		return r.data
	case <-time.After(7 * time.Second):
		t.Fatal("owned output pipe did not reach EOF")
		return nil
	}
}

func TestOwnerStreamsInputAndPreservesEnvironmentCwd(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "cwd with spaces")
	if err := os.MkdirAll(dir, 0700); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
	cmd.Dir = dir
	cmd.Env = fixtureEnv("input", map[string]string{"PP2B_VALUE": "value with spaces"})
	cmd.Env = append(cmd.Env, "=Z:=Z:\\pp2b fixture")
	p, err := startWindowsJobProcessForTest(cmd)
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	outDone, errDone := startDrain(p.Stdout), startDrain(p.Stderr)
	payload := []byte{0, 1, 2, 0xff, 'N', 'o', 'd', 'e', '\n', 0xfe}
	if _, err := p.Stdin.Write(payload); err != nil {
		t.Fatal(err)
	}
	if err := p.Stdin.Close(); err != nil {
		t.Fatal(err)
	}
	code, err := p.WaitDirect(10 * time.Second)
	if err != nil || code != 0 {
		t.Fatalf("child exit code=%d err=%v", code, err)
	}
	if err := waitForEmpty(p.job, 5*time.Second); err != nil {
		t.Fatal(err)
	}
	out, errout := takeDrain(t, outDone), takeDrain(t, errDone)
	if !bytes.Contains(out, []byte(fmt.Sprintf("INPUT_SHA=%x", sha256.Sum256(payload)))) {
		t.Fatalf("stdin payload was not preserved: %q", out)
	}
	if !bytes.Contains(out, []byte("CWD="+dir)) || !bytes.Contains(out, []byte("VALUE=value with spaces")) || !bytes.Contains(out, []byte("PSEUDO=true")) {
		t.Fatalf("child cwd/env/pseudo entries were not preserved: %q", out)
	}
	if len(errout) == 0 {
		t.Fatal("stderr was not connected to its distinct pipe")
	}
}

func TestOwnerPreservesNormalExit125And130(t *testing.T) {
	for _, expected := range []int{125, 130} {
		cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
		cmd.Env = fixtureEnv("exit", map[string]string{"PP2B_EXIT": strconv.Itoa(expected)})
		p, err := startWindowsJobProcessForTest(cmd)
		if err != nil {
			t.Fatal(err)
		}
		outDone, errDone := startDrain(p.Stdout), startDrain(p.Stderr)
		if err := p.Stdin.Close(); err != nil {
			t.Fatal(err)
		}
		code, err := p.WaitDirect(10 * time.Second)
		if err != nil || int(code) != expected {
			t.Fatalf("normal exit %d misclassified: got=%d err=%v", expected, code, err)
		}
		if err := waitForEmpty(p.job, 5*time.Second); err != nil {
			t.Fatal(err)
		}
		_ = takeDrain(t, outDone)
		_ = takeDrain(t, errDone)
		if err := p.Close(); err != nil {
			t.Fatal(err)
		}
	}
}

func TestOwnerCancelAfterDirectParentExitReapsDescendantAndDrainsBothPipes(t *testing.T) {
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
	cmd.Env = fixtureEnv("parent", map[string]string{"PP2B_READY": filepath.Join(t.TempDir(), "ready")})
	p, err := startWindowsJobProcessForTest(cmd)
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	outDone, errDone := startDrain(p.Stdout), startDrain(p.Stderr)
	code, err := p.WaitDirect(10 * time.Second)
	if err != nil || code != 0 {
		t.Fatalf("direct parent did not exit cleanly: code=%d err=%v", code, err)
	}
	active, err := p.ActiveCount()
	if err != nil || active < 1 {
		t.Fatalf("descendant was not retained in owned Job: active=%d err=%v", active, err)
	}
	if err := p.CancelAndWait(5 * time.Second); err != nil {
		t.Fatal(err)
	}
	active, err = p.ActiveCount()
	if err != nil || active != 0 {
		t.Fatalf("Job tree not empty after cancel: active=%d err=%v", active, err)
	}
	out, errout := takeDrain(t, outDone), takeDrain(t, errDone)
	if !bytes.Contains(out, []byte("DESCENDANT_READY")) || !bytes.Contains(errout, []byte("DESCENDANT_STDERR_READY")) {
		t.Fatalf("descendant did not hold/drain both pipes: stdout=%q stderr=%q", out, errout)
	}
	if err := p.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestOwnerAssignmentFailureDoesNotResumePayload(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "payload-ran")
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
	cmd.Env = fixtureEnv("marker", map[string]string{"PP2B_MARKER": marker})
	owner, err := startWithAssign(cmd, func(windows.Handle, windows.Handle) error { return errors.New("synthetic assignment failure") }, true)
	if owner != nil {
		defer owner.Close()
	}
	if err == nil || !strings.Contains(err.Error(), "synthetic assignment failure") {
		t.Fatalf("assignment failure was not propagated: %v", err)
	}
	if _, statErr := os.Stat(marker); !errors.Is(statErr, os.ErrNotExist) {
		t.Fatalf("payload ran before successful assignment: %v", statErr)
	}
}

func TestOwnerPassesParentStderrHandle(t *testing.T) {
	path := filepath.Join(t.TempDir(), "child-stderr.log")
	stderr, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer stderr.Close()
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
	cmd.Env = fixtureEnv("input", nil)
	cmd.Stderr = stderr
	p, err := startWindowsJobProcess(cmd)
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	if err := p.Stdin.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := p.WaitDirect(10 * time.Second); err != nil {
		t.Fatal(err)
	}
	if err := p.Close(); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Contains(data, []byte("INPUT_FIXTURE_STDERR")) {
		t.Fatalf("parent stderr handle was not inherited: %q", data)
	}
}

func TestOwnerRejectsExecLookupFailure(t *testing.T) {
	cmd := exec.Command("pp2b-missing-owner-fixture-7f4d8f3d")
	if cmd.Err == nil {
		t.Fatal("expected exec.Cmd lookup error")
	}
	if _, err := startWindowsJobProcess(cmd); err == nil {
		t.Fatal("missing command was not rejected")
	}
}
func TestOwnerWaitCloseAndKillDoNotDeadlock(t *testing.T) {
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerFixtureProcess$")
	cmd.Env = fixtureEnv("descendant", nil)
	p, err := startWindowsJobProcessForTest(cmd)
	if err != nil {
		t.Fatal(err)
	}
	reader := bufio.NewReader(p.Stdout)
	ready := make(chan error, 1)
	drainDone := make(chan error, 1)
	go func() {
		line, err := reader.ReadString('\n')
		if err != nil {
			ready <- err
			return
		}
		if !strings.Contains(line, "DESCENDANT_READY") {
			ready <- fmt.Errorf("unexpected child readiness line %q", line)
			return
		}
		ready <- nil
		_, err = io.Copy(io.Discard, reader)
		drainDone <- err
	}()
	select {
	case err := <-ready:
		if err != nil {
			_ = p.Close()
			t.Fatal(err)
		}
	case <-time.After(3 * time.Second):
		_ = p.Close()
		t.Fatal("child did not become ready")
	}

	waitDone := make(chan error, 1)
	go func() { waitDone <- p.Wait() }()
	waitDeadline := time.Now().Add(2 * time.Second)
	for {
		buf := make([]byte, 1<<20)
		n := runtime.Stack(buf, true)
		stack := string(buf[:n])
		if strings.Contains(stack, "(*windowsJobProcess).Wait") && strings.Contains(stack, "WaitForSingleObject") {
			break
		}
		if time.Now().After(waitDeadline) {
			_ = p.Close()
			t.Fatal("direct Wait was not observed blocked on its process handle")
		}
		runtime.Gosched()
	}

	closeDone := make(chan error, 1)
	closeStarted := make(chan struct{})
	go func() {
		close(closeStarted)
		closeDone <- p.Close()
	}()
	<-closeStarted
	lockDeadline := time.Now().Add(2 * time.Second)
	closeFinished := false
	for !closeFinished {
		select {
		case err := <-closeDone:
			if err != nil {
				t.Fatal(err)
			}
			closeFinished = true
		default:
			if !p.opMu.TryRLock() {
				break
			}
			p.opMu.RUnlock()
			if time.Now().After(lockDeadline) {
				t.Fatal("Close did not acquire the process owner lock")
			}
			runtime.Gosched()
		}
		if !p.opMu.TryRLock() {
			break
		}
		p.opMu.RUnlock()
		if time.Now().After(lockDeadline) {
			t.Fatal("Close did not acquire the process owner lock")
		}
		runtime.Gosched()
	}

	killDone := make(chan error, 1)
	go func() { killDone <- p.Kill() }()
	select {
	case err := <-killDone:
		if err != nil && !errors.Is(err, os.ErrProcessDone) {
			t.Fatalf("concurrent Kill failed: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("Kill blocked behind Close while Wait was active")
	}
	select {
	case err := <-closeDone:
		if err != nil {
			t.Fatalf("Close failed: %v", err)
		}
	case <-time.After(7 * time.Second):
		t.Fatal("Close blocked behind Wait")
	}
	select {
	case <-waitDone:
	case <-time.After(2 * time.Second):
		t.Fatal("Wait did not observe the terminated child")
	}
	select {
	case <-drainDone:
	case <-time.After(2 * time.Second):
		t.Fatal("output pipe did not close after Job cleanup")
	}
}
