package mcpclient

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.uber.org/fx"

	"github.com/openai/tunnel-client/pkg/config"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

type stubLifecycle struct {
	hooks []fx.Hook
}

func (s *stubLifecycle) Append(hook fx.Hook) {
	s.hooks = append(s.hooks, hook)
}

type stubShutdowner struct {
	ch chan struct{}
}

type delayedReapPhysicalChild struct {
	killCalled  chan struct{}
	closeCalled chan struct{}
	killOnce    sync.Once
	closeOnce   sync.Once
	inputErr    error
}

func newDelayedReapPhysicalChild(inputErr error) *delayedReapPhysicalChild {
	return &delayedReapPhysicalChild{
		killCalled:  make(chan struct{}),
		closeCalled: make(chan struct{}),
		inputErr:    inputErr,
	}
}

func (p *delayedReapPhysicalChild) Start() error           { return nil }
func (p *delayedReapPhysicalChild) PID() int               { return 4242 }
func (p *delayedReapPhysicalChild) Wait() error            { return nil }
func (p *delayedReapPhysicalChild) Signal(os.Signal) error { return nil }
func (p *delayedReapPhysicalChild) Kill() error {
	p.killOnce.Do(func() { close(p.killCalled) })
	return nil
}
func (p *delayedReapPhysicalChild) Close() error {
	return p.CloseWithContext(context.Background())
}
func (p *delayedReapPhysicalChild) CloseWithContext(context.Context) error {
	p.closeOnce.Do(func() { close(p.closeCalled) })
	return nil
}
func (p *delayedReapPhysicalChild) CloseInputWithContext(context.Context) error { return p.inputErr }
func (p *delayedReapPhysicalChild) Write(data []byte) (int, error)              { return len(data), nil }

func TestStdioRetirementWaitsForDirectReapBeforeLossCallback(t *testing.T) {
	child := newDelayedReapPhysicalChild(nil)
	waitDone := make(chan struct{})
	lossCallback := make(chan struct{})
	transport := &stdioCommandTransport{
		childProcess:    child,
		waitDone:        waitDone,
		active:          true,
		generation:      1,
		signalForwarded: true,
		onChildLost:     func() { close(lossCallback) },
	}
	waitReleased := false
	defer func() {
		if !waitReleased {
			close(waitDone)
		}
	}()

	transport.childLost(1, "synthetic child exit", nil, "child_exited")
	select {
	case <-child.killCalled:
	case <-time.After(3 * stdioChildStopGrace):
		t.Fatal("retirement did not reach forced cleanup")
	}
	select {
	case <-lossCallback:
		t.Fatal("loss callback ran before direct child Wait completed")
	default:
	}
	transport.mu.Lock()
	generation := transport.generation
	transport.mu.Unlock()
	if generation != 2 {
		t.Fatalf("generation advanced while old child wait was unverified: got %d, want invalidated generation 2", generation)
	}

	close(waitDone)
	waitReleased = true
	select {
	case <-lossCallback:
	case <-time.After(2 * stdioChildStopGrace):
		t.Fatal("loss callback did not run after direct child Wait completed")
	}
	transport.mu.Lock()
	generation = transport.generation
	transport.mu.Unlock()
	if generation != 2 {
		t.Fatalf("replacement generation started despite shutdown policy: got %d, want 2", generation)
	}
}

func TestStdioStopInputFailureStillJoinsTrackedChildCleanup(t *testing.T) {
	inputErr := errors.New("synthetic stdin close failure")
	child := newDelayedReapPhysicalChild(inputErr)
	waitDone := make(chan struct{})
	transport := &stdioCommandTransport{
		childProcess: child,
		stdin:        child,
		waitDone:     waitDone,
		started:      true,
		active:       true,
		generation:   1,
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*stdioChildStopGrace)
	defer cancel()
	stopDone := make(chan error, 1)
	go func() { stopDone <- transport.stop(ctx) }()

	select {
	case <-child.killCalled:
	case <-ctx.Done():
		t.Fatal("stop did not terminate the child after stdin close failed")
	}
	select {
	case <-child.closeCalled:
	case <-ctx.Done():
		t.Fatal("stop did not start the tracked full cleanup attempt")
	}
	select {
	case err := <-stopDone:
		t.Fatalf("stop returned before direct child Wait completed: %v", err)
	default:
	}
	close(waitDone)
	select {
	case err := <-stopDone:
		if !errors.Is(err, inputErr) {
			t.Fatalf("stop error=%v; want original stdin close failure", err)
		}
	case <-ctx.Done():
		t.Fatal("stop did not join direct child Wait after cleanup")
	}
}

type startedStdioChild struct {
	generation uint64
	pid        int
}

func expectStartedStdioChild(t *testing.T, started <-chan startedStdioChild) startedStdioChild {
	t.Helper()
	select {
	case child := <-started:
		return child
	case <-time.After(5 * time.Second):
		t.Fatal("expected stdio child to start")
		return startedStdioChild{}
	}
}

func (s *stubShutdowner) Shutdown(...fx.ShutdownOption) error {
	if s == nil || s.ch == nil {
		return nil
	}
	select {
	case s.ch <- struct{}{}:
	default:
	}
	return nil
}

func TestFilteredStdioChildEnvPreservesNonCredentialAndWindowsPseudoEntries(t *testing.T) {
	parent := []string{
		"CONTROL_PLANE_API_KEY=fake-cp", "control_plane_api_key=fake-lower-cp",
		"OPENAI_ADMIN_KEY=fake-admin", "openai_admin_key=fake-lower-admin",
		"OPENAI_API_KEY=fake-openai", "openai_api_key=fake-lower-openai",
		"TT_TEST_PARENT_KEY=fake-custom", "tt_test_parent_key=fake-lower-custom", "PATH=C:\\fixture\\bin", "HOME=C:\\fixture-home",
		"PWD=C:\\fixture-cwd", "SYSTEMROOT=C:\\Windows", "XDG_CONFIG_HOME=C:\\fixture-xdg", "LANG=C.UTF-8", "DISPLAY=:0",
		"MSYSTEM=UCRT64", "MSYS2_ROOT=C:\\msys64", "=C:=C:\\fixture-cwd",
	}
	original := append([]string(nil), parent...)
	got := filteredStdioChildEnv(parent, []string{"OPENAI_API_KEY", "TT_TEST_PARENT_KEY"})
	want := []string{
		"PATH=C:\\fixture\\bin", "HOME=C:\\fixture-home", "PWD=C:\\fixture-cwd",
		"SYSTEMROOT=C:\\Windows", "XDG_CONFIG_HOME=C:\\fixture-xdg", "LANG=C.UTF-8", "DISPLAY=:0",
		"MSYSTEM=UCRT64", "MSYS2_ROOT=C:\\msys64", "=C:=C:\\fixture-cwd",
	}
	require.Equal(t, want, got)
	unconsumed := filteredStdioChildEnv(parent, nil)
	require.Contains(t, unconsumed, "OPENAI_API_KEY=fake-openai", "OPENAI_API_KEY remains available when the parent did not consume it")
	require.Contains(t, unconsumed, "openai_api_key=fake-lower-openai", "unconsumed environment names remain available")
	require.Contains(t, unconsumed, "TT_TEST_PARENT_KEY=fake-custom")
	require.Contains(t, unconsumed, "tt_test_parent_key=fake-lower-custom")
	require.NotContains(t, unconsumed, "CONTROL_PLANE_API_KEY=fake-cp")
	require.NotContains(t, unconsumed, "OPENAI_ADMIN_KEY=fake-admin")
	require.Equal(t, original, parent, "filter must not mutate the parent environment slice")
}

func TestStdioTransportProviderPassesParentCredentialNames(t *testing.T) {
	lifecycle := &stubLifecycle{}
	factory := newStdioCommandTransportFactory(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	binding := runtimeconfig.MCPChannelBinding{CommandArgs: helperCommandArgs("exit")}
	parentNames := []string{"CUSTOM_PARENT_CREDENTIAL"}
	_, err := (stdioTransportProvider{commandFactory: factory}).Build(TransportBuildParams{
		Config:  &runtimeconfig.MCPConfig{StdioParentCredentialEnvNames: parentNames},
		Binding: binding,
	})
	require.NoError(t, err)
	child := factory.transportForChannel(binding.Channel)
	require.Equal(t, parentNames, child.parentCredentialEnvNames)
	child.mu.Lock()
	stdin, stdout := child.stdin, child.stdout
	child.mu.Unlock()
	_ = stdin.Close()
	_ = stdout.Close()
}

func TestStdioCommandTransportFiltersParentCredentialsForInitialAndReplacementChildren(t *testing.T) {
	// Fake values only. This test reads no actual credentials and the helper
	// prints presence booleans, never environment values.
	t.Setenv("CONTROL_PLANE_API_KEY", "fake-parent-cp")
	t.Setenv("OPENAI_ADMIN_KEY", "fake-parent-admin")
	t.Setenv("OPENAI_API_KEY", "fake-parent-openai")
	t.Setenv("TT_TEST_PARENT_KEY", "fake-parent-custom")
	t.Setenv("HOME", "fake-home")
	t.Setenv("PWD", "fake-pwd")
	t.Setenv("XDG_CONFIG_HOME", "fake-xdg")
	t.Setenv("LANG", "fake-locale")
	t.Setenv("DISPLAY", "fake-display")

	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), &stubLifecycle{}, &stubShutdowner{})
	transport.commandArgs = helperCommandArgs("env_probe")
	transport.parentCredentialEnvNames = []string{"OPENAI_API_KEY", "TT_TEST_PARENT_KEY"}

	for generation := uint64(1); generation <= 2; generation++ {
		_, child, stdin, stdout, _, err := transport.prepareChild(generation)
		require.NoError(t, err)
		require.NoError(t, child.Start())
		_ = stdin.Close()
		output, readErr := io.ReadAll(stdout)
		waitErr := child.Wait()
		_ = child.Close()
		require.NoError(t, readErr)
		require.NoError(t, waitErr)
		presence := make(map[string]string)
		for _, line := range strings.Split(strings.TrimSpace(string(output)), "\n") {
			parts := strings.SplitN(line, "=", 2)
			require.Len(t, parts, 2)
			presence[parts[0]] = parts[1]
		}
		for _, name := range []string{"CONTROL_PLANE_API_KEY", "OPENAI_ADMIN_KEY", "OPENAI_API_KEY", "TT_TEST_PARENT_KEY"} {
			require.Equal(t, "absent", presence[name], "child generation %d inherited %s", generation, name)
		}
		for _, name := range []string{"PATH", "HOME", "PWD", "XDG_CONFIG_HOME", "LANG", "DISPLAY"} {
			require.Equal(t, "present", presence[name], "child generation %d lost %s", generation, name)
		}
	}
	require.Equal(t, "fake-parent-cp", os.Getenv("CONTROL_PLANE_API_KEY"))
	require.Equal(t, "fake-parent-admin", os.Getenv("OPENAI_ADMIN_KEY"))
	require.Equal(t, "fake-parent-openai", os.Getenv("OPENAI_API_KEY"))
	require.Equal(t, "fake-parent-custom", os.Getenv("TT_TEST_PARENT_KEY"))
}

func TestStdioCommandTransportRequiresCommand(t *testing.T) {
	t.Parallel()

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)

	_, err := transport.Transport(&config.MCPConfig{})
	if err == nil {
		t.Fatal("expected error for missing command args")
	}
}

func TestStdioCommandTransportRejectsInvalidFailurePolicy(t *testing.T) {
	t.Parallel()
	lifecycle := &stubLifecycle{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{})
	_, err := transport.Transport(&config.MCPConfig{
		CommandArgs:        helperCommandArgs("wait"),
		StdioFailurePolicy: "unknown",
	})
	require.ErrorContains(t, err, "invalid stdio failure policy")
	require.Empty(t, lifecycle.hooks)
}

func TestStdioCommandTransportStartStop(t *testing.T) {
	t.Parallel()

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{ch: make(chan struct{}, 1)}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
	observation := NewProtocolObservation(&config.MCPConfig{TransportKind: config.MCPTransportStdio}, nil)
	transport.observation = observation

	commandArgs := helperCommandArgs("wait")
	cfg := &config.MCPConfig{
		Command:     strings.Join(commandArgs, " "),
		CommandArgs: commandArgs,
	}
	_, err := transport.Transport(cfg)
	require.NoError(t, err)
	require.Len(t, lifecycle.hooks, 1)

	hook := lifecycle.hooks[0]
	require.NotNil(t, hook.OnStart)
	require.NotNil(t, hook.OnStop)

	stop := startStdioCommand(t, hook)
	require.Equal(t, "running", observationDetails(observation).ChildState)
	require.Len(t, observationDetails(observation).ChildGeneration, 32)
	require.False(t, observationDetails(observation).Initialize.OK)

	transport.mu.Lock()
	started := transport.started
	child := transport.childProcess
	transport.mu.Unlock()
	if !started || child == nil || child.PID() == 0 {
		t.Fatal("expected stdio command process to be started")
	}

	require.NoError(t, stop())
	require.Equal(t, "closed", observationDetails(observation).ChildState)
	require.Empty(t, shutdowner.ch, "intentional stop must not request shutdown")
}

func TestStdioCommandTransportRequestsShutdownAfterExit(t *testing.T) {
	t.Parallel()

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{ch: make(chan struct{}, 1)}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
	observation := NewProtocolObservation(&config.MCPConfig{TransportKind: config.MCPTransportStdio}, nil)
	transport.observation = observation

	commandArgs := helperCommandArgs("exit")
	cfg := &config.MCPConfig{
		Command:            strings.Join(commandArgs, " "),
		CommandArgs:        commandArgs,
		StdioFailurePolicy: runtimeconfig.StdioFailurePolicyExit,
	}
	_, err := transport.Transport(cfg)
	require.NoError(t, err)
	require.Len(t, lifecycle.hooks, 1)

	hook := lifecycle.hooks[0]
	stop := startStdioCommand(t, hook)

	select {
	case <-shutdowner.ch:
	case <-time.After(5 * time.Second):
		t.Fatal("expected shutdown request after command exit")
	}
	require.Equal(t, "closed", observationDetails(observation).ChildState)

	require.NoError(t, stop())
}

func writeMSYS2CredentialProbeScript(t *testing.T) (string, string) {
	t.Helper()
	root := strings.TrimSpace(os.Getenv("MSYS2_ROOT"))
	if runtime.GOOS != "windows" || (os.Getenv("MSYSTEM") == "" && root == "") {
		t.Skip("requires Windows MSYS2")
	}
	if root == "" || !filepath.IsAbs(root) {
		t.Fatal("MSYS2_ROOT must identify the active Windows MSYS2 installation")
	}
	if _, err := os.Stat(filepath.Join(root, "usr", "bin", "bash.exe")); err != nil {
		t.Fatalf("MSYS2 bash.exe is unavailable: %v", err)
	}
	tmpRoot := filepath.Join(root, "tmp")
	if err := os.MkdirAll(tmpRoot, 0700); err != nil {
		t.Fatalf("create isolated MSYS2 temp root: %v", err)
	}
	dir, err := os.MkdirTemp(tmpRoot, "tunnel-client-env-probe-")
	if err != nil {
		t.Fatalf("create isolated MSYS2 fixture: %v", err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	script := filepath.Join(dir, "probe")
	marker := filepath.Join(dir, "first-run")
	relativeMarker, err := filepath.Rel(root, marker)
	if err != nil {
		t.Fatalf("make MSYS2 marker path: %v", err)
	}
	markerArg := "/" + filepath.ToSlash(relativeMarker)
	contents := strings.Join([]string{
		"#!/usr/bin/env bash",
		"marker=\"$1\"",
		"if [[ ! -e \"$marker\" ]]; then",
		"  for name in CONTROL_PLANE_API_KEY OPENAI_ADMIN_KEY OPENAI_API_KEY TT_TEST_PARENT_KEY; do",
		"    if [[ -v \"$name\" ]]; then exit 23; fi",
		"  done",
		"  for name in PATH HOME PWD MSYSTEM MSYS2_ROOT; do",
		"    if [[ ! -v \"$name\" ]]; then exit 24; fi",
		"  done",
		"  echo initial-ok > \"$marker\"",
		"  exit 0",
		"fi",
		"printf 'ready\\n'",
		"for name in CONTROL_PLANE_API_KEY OPENAI_ADMIN_KEY OPENAI_API_KEY TT_TEST_PARENT_KEY PATH HOME PWD MSYSTEM MSYS2_ROOT; do",
		"  if [[ -v \"$name\" ]]; then state=present; else state=absent; fi",
		"  printf '%s=%s\\n' \"$name\" \"$state\"",
		"done",
		"while IFS= read -r line; do :; done",
		"",
	}, "\n")
	if err := os.WriteFile(script, []byte(contents), 0600); err != nil {
		t.Fatalf("write isolated MSYS2 probe: %v", err)
	}
	return script, markerArg
}

type synchronizedLogBuffer struct {
	mu   sync.Mutex
	data strings.Builder
}

func (b *synchronizedLogBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.data.Write(p)
}

func (b *synchronizedLogBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.data.String()
}

func TestStdioCommandTransportMSYS2FiltersParentCredentialsOnRestart(t *testing.T) {
	root := strings.TrimSpace(os.Getenv("MSYS2_ROOT"))
	if runtime.GOOS != "windows" || (os.Getenv("MSYSTEM") == "" && root == "") {
		t.Skip("requires Windows MSYS2")
	}
	t.Setenv("CONTROL_PLANE_API_KEY", "fake-parent-cp")
	t.Setenv("OPENAI_ADMIN_KEY", "fake-parent-admin")
	t.Setenv("OPENAI_API_KEY", "fake-parent-openai")
	t.Setenv("TT_TEST_PARENT_KEY", "fake-parent-custom")

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{ch: make(chan struct{}, 1)}
	var logBuffer synchronizedLogBuffer
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(&logBuffer, nil)), lifecycle, shutdowner)
	script, markerArg := writeMSYS2CredentialProbeScript(t)
	base, err := transport.Transport(&config.MCPConfig{
		CommandArgs:                   []string{script, markerArg},
		StdioParentCredentialEnvNames: []string{"OPENAI_API_KEY", "TT_TEST_PARENT_KEY"},
	})
	require.NoError(t, err)
	require.Same(t, transport, base)
	transport.mu.Lock()
	resolvedPath := transport.cmd.Path
	transport.mu.Unlock()
	require.Equal(t, filepath.Join(root, "usr", "bin", "bash.exe"), resolvedPath)

	started := make(chan startedStdioChild, 2)
	transport.onChildStarted = func(generation uint64, pid int) {
		started <- startedStdioChild{generation: generation, pid: pid}
	}
	lost := make(chan struct {
		generation uint64
		err        error
	}, 2)
	transport.SetOnChildLost(func() {
		_, connectErr := transport.Connect(context.Background())
		lost <- struct {
			generation uint64
			err        error
		}{generation: transport.Generation(), err: connectErr}
	})
	stop := startStdioCommand(t, lifecycle.hooks[0])
	first := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(1), first.generation)
	select {
	case got := <-lost:
		require.Equal(t, uint64(2), got.generation)
		require.ErrorIs(t, got.err, errStdioChildRestarting)
	case <-time.After(5 * time.Second):
		t.Fatal("expected initial MSYS2 Bash child loss")
	}
	initialStatus, err := os.ReadFile(filepath.Join(filepath.Dir(script), "first-run"))
	require.NoError(t, err)
	require.Equal(t, "initial-ok\n", string(initialStatus))

	second := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(3), second.generation)
	require.NotEqual(t, first.pid, second.pid)
	require.Equal(t, second.pid, transport.StdioRuntimeInfo().PID)
	wantEnvStatus := "ready\nCONTROL_PLANE_API_KEY=absent\nOPENAI_ADMIN_KEY=absent\nOPENAI_API_KEY=absent\nTT_TEST_PARENT_KEY=absent\nPATH=present\nHOME=present\nPWD=present\nMSYSTEM=present\nMSYS2_ROOT=present\n"
	gotEnvStatus := make([]byte, len(wantEnvStatus))
	transport.mu.Lock()
	reader := transport.transport.Reader
	transport.mu.Unlock()
	envStatusDone := make(chan error, 1)
	go func() {
		_, readErr := io.ReadFull(reader, gotEnvStatus)
		envStatusDone <- readErr
	}()
	select {
	case readErr := <-envStatusDone:
		require.NoError(t, readErr)
		require.Equal(t, wantEnvStatus, string(gotEnvStatus))
	case <-time.After(5 * time.Second):
		t.Fatal("expected replacement MSYS2 child credential presence report")
	}
	require.Equal(t, "fake-parent-cp", os.Getenv("CONTROL_PLANE_API_KEY"))
	require.Equal(t, "fake-parent-admin", os.Getenv("OPENAI_ADMIN_KEY"))
	require.Equal(t, "fake-parent-openai", os.Getenv("OPENAI_API_KEY"))
	require.Equal(t, "fake-parent-custom", os.Getenv("TT_TEST_PARENT_KEY"))
	select {
	case <-shutdowner.ch:
		t.Fatal("restart policy requested parent shutdown")
	default:
	}

	require.NoError(t, stop())
	for _, fakeValue := range []string{"fake-parent-cp", "fake-parent-admin", "fake-parent-openai", "fake-parent-custom"} {
		require.NotContains(t, logBuffer.String(), fakeValue)
	}
}

func TestStdioCommandTransportRestartsExitedChild(t *testing.T) {
	t.Parallel()

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{ch: make(chan struct{}, 1)}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
	transport.observation = NewProtocolObservation(&config.MCPConfig{TransportKind: config.MCPTransportStdio}, nil)
	started := make(chan startedStdioChild, 2)
	transport.onChildStarted = func(generation uint64, pid int) {
		started <- startedStdioChild{generation: generation, pid: pid}
	}
	type loss struct {
		generation uint64
		err        error
	}
	lost := make(chan loss, 2)
	transport.SetOnChildLost(func() {
		_, err := transport.Connect(context.Background())
		lost <- loss{generation: transport.Generation(), err: err}
	})
	commandArgs := helperCommandArgs("exit_once:" + filepath.Join(t.TempDir(), "first-run"))
	base, err := transport.Transport(&config.MCPConfig{CommandArgs: commandArgs})
	require.NoError(t, err)
	require.Same(t, transport, base)
	stop := startStdioCommand(t, lifecycle.hooks[0])
	first := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(1), first.generation)

	select {
	case got := <-lost:
		require.Equal(t, uint64(2), got.generation)
		require.ErrorIs(t, got.err, errStdioChildRestarting)
	case <-time.After(5 * time.Second):
		t.Fatal("expected initial child loss")
	}
	second := expectStartedStdioChild(t, started)
	require.Equal(t, uint64(3), second.generation)
	require.NotEqual(t, first.pid, second.pid)
	require.Equal(t, second.pid, transport.StdioRuntimeInfo().PID)
	require.Equal(t, "running", observationDetails(transport.observation).ChildState)
	// Read the helper handshake before Connect starts the SDK's stdout reader.
	ready := make([]byte, len("ready\n"))
	readyErr := make(chan error, 1)
	go func() {
		_, err := io.ReadFull(transport.transport.Reader, ready)
		readyErr <- err
	}()
	select {
	case err := <-readyErr:
		require.NoError(t, err)
		require.Equal(t, "ready\n", string(ready))
	case <-time.After(5 * time.Second):
		t.Fatal("expected replacement helper signal handler to be ready")
	}
	connection, err := transport.Connect(context.Background())
	require.NoError(t, err)
	versioned, ok := connection.(interface{ physicalGeneration() (uint64, bool) })
	require.True(t, ok)
	physicalGeneration, known := versioned.physicalGeneration()
	require.True(t, known)
	require.Equal(t, uint64(3), physicalGeneration)
	select {
	case <-shutdowner.ch:
		t.Fatal("restart policy requested parent shutdown")
	default:
	}

	if runtime.GOOS == "windows" {
		// Windows cannot forward SIGTERM to the replacement helper. The
		// restart assertions above still run on that platform.
		require.NoError(t, stop())
		return
	}
	transport.forwardSignal(nil, syscall.SIGTERM)
	select {
	case <-shutdowner.ch:
	case <-time.After(5 * time.Second):
		t.Fatal("expected graceful parent shutdown after forwarding signal to replacement")
	}
	stoppedGeneration := transport.Generation()
	require.NoError(t, stop())
	require.Equal(t, stoppedGeneration, transport.Generation())
}

func TestStdioCommandTransportRestartsAfterPipeLoss(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		mode string
	}{
		{name: "stdout_eof", mode: "stdout_eof"},
		{name: "stdin_write_failed", mode: "stdin_closed"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if runtime.GOOS == "windows" && tc.mode == "stdin_closed" {
				t.Skip("SIGTERM cannot terminate the closed-stdin helper on Windows")
			}
			lifecycle := &stubLifecycle{}
			shutdowner := &stubShutdowner{ch: make(chan struct{}, 1)}
			transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
			transport.observation = NewProtocolObservation(&config.MCPConfig{TransportKind: config.MCPTransportStdio}, nil)
			started := make(chan startedStdioChild, 2)
			transport.onChildStarted = func(generation uint64, pid int) {
				started <- startedStdioChild{generation: generation, pid: pid}
			}
			lost := make(chan struct{}, 2)
			transport.SetOnChildLost(func() { lost <- struct{}{} })
			_, err := transport.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs(tc.mode)})
			require.NoError(t, err)
			stop := startStdioCommand(t, lifecycle.hooks[0])
			first := expectStartedStdioChild(t, started)

			switch tc.mode {
			case "stdout_eof":
				_, err = transport.transport.Reader.Read(make([]byte, 1))
				require.ErrorIs(t, err, io.EOF)
			case "stdin_closed":
				ready := make([]byte, len("ready\n"))
				_, err = io.ReadFull(transport.transport.Reader, ready)
				require.NoError(t, err)
				_, err = transport.transport.Writer.Write([]byte("request"))
				require.Error(t, err)
			}

			select {
			case <-lost:
			case <-time.After(5 * time.Second):
				t.Fatal("expected child-loss callback")
			}
			second := expectStartedStdioChild(t, started)
			require.Equal(t, uint64(3), second.generation)
			require.NotEqual(t, first.pid, second.pid)
			require.Equal(t, second.pid, transport.StdioRuntimeInfo().PID)
			require.Empty(t, lost, "concurrent loss paths must be coalesced")
			select {
			case <-shutdowner.ch:
				t.Fatal("restart policy requested parent shutdown")
			default:
			}
			require.NoError(t, stop())
		})
	}
}

func TestStdioCommandTransportStopCancelsRestart(t *testing.T) {
	t.Parallel()
	lifecycle := &stubLifecycle{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{ch: make(chan struct{}, 1)})
	started := make(chan startedStdioChild, 2)
	transport.onChildStarted = func(generation uint64, pid int) {
		started <- startedStdioChild{generation: generation, pid: pid}
	}
	lost := make(chan struct{}, 1)
	transport.SetOnChildLost(func() { lost <- struct{}{} })
	_, err := transport.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("exit")})
	require.NoError(t, err)
	stop := startStdioCommand(t, lifecycle.hooks[0])
	expectStartedStdioChild(t, started)
	select {
	case <-lost:
	case <-time.After(5 * time.Second):
		t.Fatal("expected child loss")
	}
	require.NoError(t, stop())
	require.Equal(t, uint64(2), transport.Generation())
	require.Zero(t, transport.StdioRuntimeInfo().PID)
	require.Empty(t, started, "stop must prevent a new child")
}

func TestStdioCommandTransportParentSignalDuringRestart(t *testing.T) {
	t.Parallel()
	var transport *stdioCommandTransport
	lost := make(chan struct{}, 1)
	app := fx.New(
		fx.NopLogger,
		fx.Invoke(func(lifecycle fx.Lifecycle, shutdowner fx.Shutdowner) error {
			transport = newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
			transport.SetOnChildLost(func() { lost <- struct{}{} })
			_, err := transport.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("exit")})
			return err
		}),
	)
	require.NoError(t, app.Err())
	require.NoError(t, app.Start(context.Background()))
	select {
	case <-lost:
	case <-time.After(5 * time.Second):
		t.Fatal("expected child loss before parent signal")
	}
	transport.forwardSignal(nil, syscall.SIGTERM)
	select {
	case shutdown := <-app.Wait():
		require.Equal(t, 0, shutdown.ExitCode)
	case <-time.After(5 * time.Second):
		t.Fatal("expected graceful shutdown during recovery")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	require.NoError(t, app.Stop(ctx))
	require.Equal(t, uint64(2), transport.Generation())
	require.Zero(t, transport.StdioRuntimeInfo().PID)
}

func TestStdioCommandTransportCrashLoopBackoff(t *testing.T) {
	t.Parallel()
	lifecycle := &stubLifecycle{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, &stubShutdowner{ch: make(chan struct{}, 1)})
	lost := make(chan struct{}, 16)
	transport.SetOnChildLost(func() { lost <- struct{}{} })
	_, err := transport.Transport(&config.MCPConfig{CommandArgs: helperCommandArgs("exit")})
	require.NoError(t, err)
	stop := startStdioCommand(t, lifecycle.hooks[0])
	for range 2 {
		select {
		case <-lost:
		case <-time.After(5 * time.Second):
			t.Fatal("expected two child losses")
		}
	}
	transport.mu.Lock()
	delay := transport.restartDelay
	transport.mu.Unlock()
	require.GreaterOrEqual(t, delay, 2*stdioRestartInitialDelay)
	require.NoError(t, stop())
}

func TestStdioCommandTransportShutdownExitCodes(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name     string
		mode     string
		exitCode int
	}{
		{name: "child_exit", mode: "exit", exitCode: 1},
		{name: "stdout_eof", mode: "stdout_eof", exitCode: 1},
		{name: "stdin_closed", mode: "stdin_closed", exitCode: 1},
		{name: "forwarded_parent_signal", mode: "wait", exitCode: 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if runtime.GOOS == "windows" && (tc.name == "stdin_closed" || tc.name == "forwarded_parent_signal") {
				t.Skip("SIGTERM cannot terminate the closed-stdin helper on Windows")
			}

			var transport *stdioCommandTransport
			commandArgs := helperCommandArgs(tc.mode)
			app := fx.New(
				fx.NopLogger,
				fx.Invoke(func(lifecycle fx.Lifecycle, shutdowner fx.Shutdowner) error {
					transport = newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)
					transport.observation = NewProtocolObservation(&config.MCPConfig{TransportKind: config.MCPTransportStdio}, nil)
					_, err := transport.Transport(&config.MCPConfig{
						Command:            strings.Join(commandArgs, " "),
						CommandArgs:        commandArgs,
						StdioFailurePolicy: runtimeconfig.StdioFailurePolicyExit,
					})
					return err
				}),
			)
			require.NoError(t, app.Err())
			require.NoError(t, app.Start(context.Background()))
			t.Cleanup(func() {
				ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
				defer cancel()
				require.NoError(t, app.Stop(ctx))
			})

			switch tc.name {
			case "stdout_eof":
				_, err := transport.transport.Reader.Read(make([]byte, 1))
				require.ErrorIs(t, err, io.EOF)
			case "stdin_closed":
				ready := make([]byte, len("ready\n"))
				_, err := io.ReadFull(transport.transport.Reader, ready)
				require.NoError(t, err)
				require.Equal(t, "ready\n", string(ready))
				_, err = transport.transport.Writer.Write([]byte("request"))
				require.Error(t, err)
			case "forwarded_parent_signal":
				transport.forwardSignal(transport.cmd, syscall.SIGTERM)
				// Ensure the helper exits even if it has not processed SIGTERM yet.
				_ = transport.stdin.Close()
			}

			select {
			case shutdown := <-app.Wait():
				require.Equal(t, tc.exitCode, shutdown.ExitCode)
			case <-time.After(5 * time.Second):
				t.Fatal("expected shutdown request after unexpected stdio closure")
			}
		})
	}
}

func TestStdioEOFReaderCallsOnEOF(t *testing.T) {
	t.Parallel()

	called := false
	reader := &stdioEOFReader{
		reader: strings.NewReader(""),
		onEOF: func() {
			called = true
		},
	}

	_, err := reader.Read(make([]byte, 1))

	require.ErrorIs(t, err, io.EOF)
	require.True(t, called)
}

func TestStdioErrWriterCallsOnWriteError(t *testing.T) {
	t.Parallel()

	writeErr := errors.New("write failed")
	var gotErr error
	writer := &stdioErrWriter{
		writer: errWriter{err: writeErr},
		onError: func(err error) {
			gotErr = err
		},
	}

	_, err := writer.Write([]byte("request"))

	require.ErrorIs(t, err, writeErr)
	require.ErrorIs(t, gotErr, writeErr)
}

func TestStdioCommandTransportRuntimeInfo(t *testing.T) {
	t.Parallel()

	lifecycle := &stubLifecycle{}
	shutdowner := &stubShutdowner{}
	transport := newStdioCommandTransport(slog.New(slog.NewTextHandler(io.Discard, nil)), lifecycle, shutdowner)

	commandArgs := helperCommandArgs("wait")
	cfg := &config.MCPConfig{
		Command:     strings.Join(commandArgs, " "),
		CommandArgs: commandArgs,
	}
	_, err := transport.Transport(cfg)
	require.NoError(t, err)
	require.Len(t, lifecycle.hooks, 1)

	hook := lifecycle.hooks[0]
	stop := startStdioCommand(t, hook)

	info := transport.StdioRuntimeInfo()
	require.Equal(t, cfg.Command, info.Command)
	require.Greater(t, info.PID, 0)

	require.NoError(t, stop())
}

func startStdioCommand(t *testing.T, hook fx.Hook) func() error {
	t.Helper()
	require.NoError(t, hook.OnStart(context.Background()))
	stop := sync.OnceValue(func() error {
		// Windows helpers exit through stdin EOF; race-instrumented children
		// also need time for the race detector's exit delay.
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		return hook.OnStop(ctx)
	})
	t.Cleanup(func() { require.NoError(t, stop()) })
	return stop
}

func helperCommandArgs(mode string) []string {
	return []string{os.Args[0], "-test.run=^TestHelperProcess$", "--", mode}
}

func TestHelperProcess(t *testing.T) {
	t.Parallel()

	if len(os.Args) != 4 || os.Args[2] != "--" {
		return
	}
	switch os.Args[3] {
	case "exit":
		os.Exit(0)
	case "stdout_eof":
		_ = os.Stdout.Close()
		_, _ = io.Copy(io.Discard, os.Stdin)
		os.Exit(0)
	case "stdin_closed":
		// Arm shutdown before publishing readiness: the parent can immediately
		// detect the broken pipe and terminate this helper.
		signals := make(chan os.Signal, 1)
		signal.Notify(signals, syscall.SIGTERM)
		_ = os.Stdin.Close()
		_, _ = io.WriteString(os.Stdout, "ready\n")
		<-signals
		os.Exit(0)
	case "env_probe":
		for _, name := range []string{
			"CONTROL_PLANE_API_KEY", "OPENAI_ADMIN_KEY", "OPENAI_API_KEY", "TT_TEST_PARENT_KEY",
			"PATH", "HOME", "PWD", "XDG_CONFIG_HOME", "LANG", "DISPLAY", "MSYSTEM", "MSYS2_ROOT",
		} {
			_, ok := os.LookupEnv(name)
			state := "absent"
			if ok {
				state = "present"
			}
			_, _ = fmt.Fprintf(os.Stdout, "%s=%s\n", name, state)
		}
		os.Exit(0)
	default:
		if marker, ok := strings.CutPrefix(os.Args[3], "exit_once:"); ok {
			if file, err := os.OpenFile(marker, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600); err == nil {
				_ = file.Close()
				os.Exit(0)
			}
			// Bazel test binaries install a SIGTERM handler that consumes the
			// signal. Register our own before announcing readiness so the test
			// does not depend on signaling the child before that handler starts.
			signals := make(chan os.Signal, 1)
			signal.Notify(signals, syscall.SIGTERM)
			go func() {
				<-signals
				os.Exit(0)
			}()
			_, _ = io.WriteString(os.Stdout, "ready\n")
		}
		_, _ = io.Copy(io.Discard, os.Stdin)
		os.Exit(0)
	}
}

type errWriter struct {
	err error
}

func (w errWriter) Write([]byte) (int, error) {
	return 0, w.err
}
