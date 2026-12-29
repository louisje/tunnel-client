package mcpclient

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/exec"

	"os/signal"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"go.uber.org/fx"

	tclog "github.com/openai/tunnel-client/pkg/log"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
	"github.com/openai/tunnel-client/pkg/shell2exec"
)

type stdioCommandTransport struct {
	logger                *slog.Logger
	lifecycleLog          stdioLifecycleLogger
	lifecycle             fx.Lifecycle
	shutdowner            fx.Shutdowner
	observation           *ProtocolObservation
	observationGeneration string

	mu                       sync.Mutex
	commandArgs              []string
	parentCredentialEnvNames []string
	policy                   runtimeconfig.StdioFailurePolicy
	generation               uint64
	childStartedAt           time.Time
	restartDelay             time.Duration
	active                   bool
	recovering               bool
	recoveryCancel           context.CancelFunc
	recoveryDone             chan struct{}
	recoveryErr              error
	onChildLost              func()
	muxOwner                 *multiplexedStdioFactory
	onMuxChildLost           func(uint64)
	onChildStarted           func(uint64, int)
	cmd                      *exec.Cmd
	childProcess             stdioPhysicalChild
	stdin                    io.WriteCloser
	stdout                   io.ReadCloser
	transport                *mcp.IOTransport
	waitDone                 chan struct{}
	signals                  chan os.Signal
	started                  bool
	stopping                 bool
	signalForwarded          bool

	commandLabel string
	shutdownOnce sync.Once
}

// A failed child is retired before a replacement starts. The delay also
// bounds a crash loop without holding a dispatcher request open.
const (
	stdioRestartInitialDelay = 100 * time.Millisecond
	stdioRestartMaxDelay     = 5 * time.Second
	stdioRestartStableTime   = 30 * time.Second
	stdioChildStopGrace      = time.Second
)

var errStdioChildRestarting = errors.New("mcpclient: stdio MCP command is restarting")

// The shared transport must identify the generation of the connection it got,
// even if the child exits between Connect returning and its caller resuming.
type stdioGenerationConnection struct {
	mcp.Connection
	generation uint64
	mode       string
	owner      *stdioCommandTransport
}

func (c *stdioGenerationConnection) Write(ctx context.Context, msg jsonrpc.Message) error {
	return c.Connection.Write(ctx, withStdioInitializeMode(msg, c.mode))
}

func (c *stdioGenerationConnection) physicalGeneration() (uint64, bool) {
	return c.generation, true
}

// StdioRuntimeInfo describes the active stdio MCP process details.
type StdioRuntimeInfo struct {
	PID     int    `json:"pid,omitempty"`
	Command string `json:"command,omitempty"`
}

// StdioRuntimeInfoProvider exposes runtime details for stdio transport.
type StdioRuntimeInfoProvider interface {
	StdioRuntimeInfo() StdioRuntimeInfo
}

func newStdioCommandTransport(logger *slog.Logger, lifecycle fx.Lifecycle, shutdowner fx.Shutdowner) *stdioCommandTransport {
	if logger != nil {
		logger = logger.With(
			slog.String(tclog.FieldComponent, tclog.ComponentMcpClient),
			slog.String("transport", "stdio"),
		)
	}
	return &stdioCommandTransport{
		logger:     logger,
		lifecycle:  lifecycle,
		shutdowner: shutdowner,
	}
}

func (t *stdioCommandTransport) Transport(cfg *runtimeconfig.MCPConfig) (mcp.Transport, error) {
	if cfg == nil {
		return nil, errors.New("mcpclient: mcp config is required for stdio transport")
	}
	if len(cfg.CommandArgs) == 0 {
		return nil, errors.New("mcpclient: mcp.command is required for stdio transport")
	}
	if t.lifecycle == nil {
		return nil, errors.New("mcpclient: lifecycle is required for stdio transport")
	}
	if cfg.StdioFailurePolicy != "" && cfg.StdioFailurePolicy != runtimeconfig.StdioFailurePolicyRestart && cfg.StdioFailurePolicy != runtimeconfig.StdioFailurePolicyExit {
		return nil, errors.New("mcpclient: invalid stdio failure policy")
	}

	t.mu.Lock()
	defer t.mu.Unlock()

	if t.transport != nil {
		return t, nil
	}

	t.commandArgs = append([]string(nil), cfg.CommandArgs...)
	t.parentCredentialEnvNames = append([]string(nil), cfg.StdioParentCredentialEnvNames...)
	t.policy = cfg.StdioFailurePolicy
	t.commandLabel = strings.TrimSpace(cfg.Command)
	if t.commandLabel == "" {
		t.commandLabel = strings.Join(cfg.CommandArgs, " ")
	}
	t.generation = 1
	cmd, childProcess, stdin, stdout, transport, err := t.prepareChild(t.generation)
	if err != nil {
		return nil, err
	}
	t.cmd, t.childProcess, t.stdin, t.stdout, t.transport = cmd, childProcess, stdin, stdout, transport
	t.waitDone = make(chan struct{})

	t.lifecycle.Append(fx.Hook{
		OnStart: t.start,
		OnStop:  t.stop,
	})

	return t, nil
}

// Connect never waits for a replacement child. This lets each failed logical
// request complete and allows the next request to use a fresh MCP session.
func (t *stdioCommandTransport) Connect(ctx context.Context) (mcp.Connection, error) {
	return t.connectOwned(ctx, nil)
}

func (t *stdioCommandTransport) connectOwned(ctx context.Context, owner *multiplexedStdioFactory) (mcp.Connection, error) {
	t.mu.Lock()
	if t.muxOwner != owner {
		t.mu.Unlock()
		return nil, fmt.Errorf("raw stdio transport owned by multiplexer")
	}
	if !t.active || t.stopping || t.transport == nil {
		t.mu.Unlock()
		return nil, errStdioChildRestarting
	}
	transport := t.transport
	if owner != nil {
		if _, ok := transport.Reader.(*multiplexedFrameReader); !ok {
			transport.Reader = &multiplexedFrameReader{reader: transport.Reader, limit: multiplexedResponseLimit}
		}
	}
	generation := t.generation
	t.mu.Unlock()

	conn, err := transport.Connect(ctx)
	if err != nil {
		return nil, err
	}
	t.mu.Lock()
	stillCurrent := t.active && !t.stopping && t.generation == generation && t.muxOwner == owner
	t.mu.Unlock()
	if !stillCurrent {
		_ = conn.Close()
		return nil, errStdioChildRestarting
	}
	mode := "serialized"
	if owner != nil {
		mode = "multiplexed"
	}
	return &stdioGenerationConnection{Connection: conn, generation: generation, mode: mode, owner: t}, nil
}

func (t *stdioCommandTransport) Generation() uint64 {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.generation
}

func (t *stdioCommandTransport) SetOnChildLost(callback func()) {
	t.mu.Lock()
	if t.muxOwner == nil {
		t.onChildLost = callback
	}
	t.mu.Unlock()
}

func (t *stdioCommandTransport) prepareChild(generation uint64) (*exec.Cmd, stdioPhysicalChild, io.WriteCloser, io.ReadCloser, *mcp.IOTransport, error) {
	cmd, err := shell2exec.Resolve(t.commandArgs)
	if err != nil {
		return nil, nil, nil, nil, nil, fmt.Errorf("mcpclient: resolve stdio command: %w", err)
	}
	cmd.Env = filteredStdioChildEnv(cmd.Environ(), t.parentCredentialEnvNames)
	cmd.Stderr = os.Stderr
	child, stdin, stdout, err := newStdioPhysicalChild(cmd)
	if err != nil {
		return nil, nil, nil, nil, nil, fmt.Errorf("mcpclient: prepare stdio child: %w", err)
	}
	transport := &mcp.IOTransport{
		Reader: &stdioEOFReader{reader: stdout, onEOF: func() { t.childLost(generation, "stdio MCP command stdout closed", io.EOF, "child_transport_closed") }},
		Writer: &stdioErrWriter{writer: stdin, onError: func(err error) {
			t.childLost(generation, "stdio MCP command stdin write failed", err, "child_transport_closed")
		}},
	}
	return cmd, child, stdin, stdout, transport, nil
}

func filteredStdioChildEnv(parent []string, parentCredentialEnvNames []string) []string {
	blocked := map[string]struct{}{
		"CONTROL_PLANE_API_KEY": {},
		"OPENAI_ADMIN_KEY":      {},
	}
	for _, name := range parentCredentialEnvNames {
		if name != "" {
			blocked[strings.ToUpper(name)] = struct{}{}
		}
	}
	child := make([]string, 0, len(parent))
	for _, entry := range parent {
		// Preserve Windows pseudo-environment entries such as =C:=... .
		name, _, hasValue := strings.Cut(entry, "=")
		if hasValue {
			if _, deny := blocked[strings.ToUpper(name)]; deny {
				continue
			}
		}
		child = append(child, entry)
	}
	return child
}

func (t *stdioCommandTransport) start(ctx context.Context) error {
	t.mu.Lock()
	cmd, child := t.cmd, t.childProcess
	if cmd == nil || child == nil || t.started {
		t.mu.Unlock()
		return nil
	}
	if err := child.Start(); err != nil {
		closeErr := waitCleanupBounded(ctx, child)
		if closeErr != nil {
			t.recoveryErr = errors.Join(t.recoveryErr, closeErr)
		}
		t.mu.Unlock()
		return errors.Join(fmt.Errorf("mcpclient: start stdio command: %w", err), closeErr)
	}
	t.started, t.active = true, true
	t.childStartedAt = time.Now()
	if t.observation != nil {
		t.observationGeneration = t.observation.beginChild()
		t.observation.childStarted(t.observationGeneration)
	}
	waitDone, generation, onChildStarted := t.waitDone, t.generation, t.onChildStarted
	pid := child.PID()
	t.mu.Unlock()
	t.logInfo(ctx, "stdio MCP command started")
	t.startSignalForwarding()
	if onChildStarted != nil {
		onChildStarted(generation, pid)
	}
	go t.waitForExit(child, waitDone, generation)
	return nil
}

func (t *stdioCommandTransport) stop(ctx context.Context) error {
	defer t.lifecycleLog.close()
	t.mu.Lock()
	t.stopping, t.active = true, false
	child, stdin := t.childProcess, t.stdin
	waitDone, cancel, recoveryDone := t.waitDone, t.recoveryCancel, t.recoveryDone
	observationGeneration, started := t.observationGeneration, t.started
	t.mu.Unlock()
	t.stopSignalForwarding()
	if cancel != nil {
		cancel()
	}
	if recoveryDone != nil {
		select {
		case <-recoveryDone:
			t.mu.Lock()
			err, recoveryChild, recoveryWaitDone := t.recoveryErr, t.childProcess, t.waitDone
			t.mu.Unlock()
			if err != nil && recoveryChild != nil {
				cleanupErr := waitCleanupBounded(ctx, recoveryChild)
				if recoveryWaitDone != nil {
					cleanupErr = errors.Join(cleanupErr, waitDirectChildBounded(ctx, recoveryWaitDone))
				}
				return errors.Join(err, cleanupErr)
			}
			return err
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	if child == nil {
		return nil
	}
	if !started {
		t.mu.Lock()
		recoveryErr := t.recoveryErr
		t.mu.Unlock()
		cleanupErr := waitCleanupBounded(ctx, child)
		if waitDone != nil {
			cleanupErr = errors.Join(cleanupErr, waitDirectChildBounded(ctx, waitDone))
		}
		return errors.Join(recoveryErr, cleanupErr)
	}
	if t.observation != nil {
		t.observation.childClosed(observationGeneration, "child_stopped")
	}
	if err := closeStdioInputBounded(ctx, child, stdin); err != nil {
		return errors.Join(err, terminateChildAndWait(child, waitDone))
	}
	_ = child.Signal(syscall.SIGTERM)
	grace := time.NewTimer(stdioChildStopGrace)
	defer grace.Stop()
	select {
	case <-waitDone:
	case <-ctx.Done():
		grace.Stop()
		return errors.Join(ctx.Err(), terminateChildAndWait(child, waitDone))
	case <-grace.C:
		cleanupErr := terminateChildAndWait(child, waitDone)
		if ctx.Err() != nil {
			return errors.Join(ctx.Err(), cleanupErr)
		}
		return cleanupErr
	}
	return closeAndWaitChildBounded(ctx, child, waitDone)
}

func (t *stdioCommandTransport) waitForExit(child stdioPhysicalChild, waitDone chan struct{}, generation uint64) {
	err := child.Wait()
	if err != nil {
		t.logWarn(context.Background(), "stdio MCP command exited")
	} else {
		t.logInfo(context.Background(), "stdio MCP command exited")
	}
	close(waitDone)
	t.childLost(generation, "stdio MCP command exited", err, "child_exited")
}

// childLost arbitrates the three ways a child can disappear. Only the first
// failure for a generation invalidates the logical connection or starts a
// recovery. The callback runs outside the mutex, before a new child is visible.
func (t *stdioCommandTransport) childLost(generation uint64, reason string, cause error, observationReason string) {
	t.mu.Lock()
	if t.stopping || !t.active || t.generation != generation {
		t.mu.Unlock()
		return
	}
	t.active, t.recovering = false, true
	t.generation++
	if t.restartDelay == 0 || time.Since(t.childStartedAt) >= stdioRestartStableTime {
		t.restartDelay = stdioRestartInitialDelay
	} else {
		t.restartDelay *= 2
		if t.restartDelay > stdioRestartMaxDelay {
			t.restartDelay = stdioRestartMaxDelay
		}
	}
	delay, callback, muxCallback := t.restartDelay, t.onChildLost, t.onMuxChildLost
	policy, signalForwarded := t.policy, t.signalForwarded
	child, stdin, stdout, waitDone := t.childProcess, t.stdin, t.stdout, t.waitDone
	observationGeneration := t.observationGeneration
	recoveryCtx, recoveryCancel := context.WithCancel(context.Background())
	recoveryDone := make(chan struct{})
	t.recoveryCancel, t.recoveryDone, t.recoveryErr = recoveryCancel, recoveryDone, nil
	t.mu.Unlock()
	if t.observation != nil {
		t.observation.childClosed(observationGeneration, observationReason)
	}
	if !signalForwarded && policy != runtimeconfig.StdioFailurePolicyExit {
		t.logWarn(context.Background(), "stdio MCP command failed; restarting child", slog.String("reason", reason))
	}
	go func() {
		defer close(recoveryDone)
		defer recoveryCancel()
		if err := t.retireChild(recoveryCtx, child, stdin, stdout, waitDone); err != nil {
			t.mu.Lock()
			if t.recoveryDone == recoveryDone {
				t.recoveryErr = err
			}
			t.mu.Unlock()
			t.logWarn(context.Background(), "stdio MCP child cleanup unverified", slog.String("error", err.Error()))
			t.requestShutdown("stdio MCP child cleanup unverified", err)
			return
		}
		if muxCallback != nil {
			muxCallback(generation)
		} else if callback != nil {
			callback()
		}
		if signalForwarded || policy == runtimeconfig.StdioFailurePolicyExit {
			t.requestShutdown(reason, cause)
			return
		}
		t.restartChild(recoveryCtx, recoveryDone, delay)
	}()
}

func (t *stdioCommandTransport) retainCleanupOwner(child stdioPhysicalChild, stdin io.WriteCloser, stdout io.ReadCloser, err error) {
	if err == nil {
		return
	}
	t.mu.Lock()
	t.childProcess, t.stdin, t.stdout = child, stdin, stdout
	t.started, t.active, t.recovering = false, false, false
	t.recoveryErr = errors.Join(t.recoveryErr, err)
	t.mu.Unlock()
	t.logWarn(context.Background(), "stdio MCP child cleanup unverified", slog.String("error", err.Error()))
	t.requestShutdown("stdio MCP child cleanup unverified", err)
}
func (t *stdioCommandTransport) restartChild(ctx context.Context, recoveryDone chan struct{}, delay time.Duration) {
	for {
		timer := time.NewTimer(delay)
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
		t.mu.Lock()
		generation := t.generation + 1
		t.mu.Unlock()
		cmd, child, stdin, stdout, transport, err := t.prepareChild(generation)
		if err == nil {
			t.mu.Lock()
			if t.stopping || ctx.Err() != nil {
				t.mu.Unlock()
				if closeErr := waitCleanupBounded(ctx, child); closeErr != nil {
					t.retainCleanupOwner(child, stdin, stdout, closeErr)
				}
				return
			}
			err = child.Start()
			if err == nil {
				t.cmd, t.childProcess, t.stdin, t.stdout, t.transport = cmd, child, stdin, stdout, transport
				t.waitDone = make(chan struct{})
				t.generation = generation
				t.childStartedAt = time.Now()
				t.restartDelay = delay
				if t.observation != nil {
					t.observationGeneration = t.observation.beginChild()
					t.observation.childStarted(t.observationGeneration)
				}
				t.active, t.recovering = true, false
				waitDone, onChildStarted := t.waitDone, t.onChildStarted
				t.mu.Unlock()
				t.logInfo(context.Background(), "stdio MCP command restarted")
				go t.waitForExit(child, waitDone, generation)
				if onChildStarted != nil {
					onChildStarted(generation, child.PID())
				}
				t.mu.Lock()
				stopping := t.stopping || ctx.Err() != nil
				if !stopping && t.recoveryDone == recoveryDone {
					t.recoveryCancel = nil
					t.recoveryDone = nil
				}
				t.mu.Unlock()
				if stopping {
					_ = child.Kill()
					select {
					case <-waitDone:
					case <-ctx.Done():
					case <-time.After(stdioChildStopGrace):
					}
					// stop has already cancelled the recovery context. Cleanup must
					// outlive that signal so the recovery owner can finish or retain
					// an explicit cleanup error instead of storing context.Canceled.
					cleanupCtx, cleanupCancel := context.WithTimeout(context.Background(), stdioChildStopGrace)
					cleanupErr := closeAndWaitChildBounded(cleanupCtx, child, waitDone)
					cleanupCancel()
					if cleanupErr != nil {
						t.retainCleanupOwner(child, stdin, stdout, cleanupErr)
					}
				}
				return
			}
			t.mu.Unlock()
			if closeErr := waitCleanupBounded(ctx, child); closeErr != nil {
				t.retainCleanupOwner(child, stdin, stdout, closeErr)
				return
			}
		}
		if ctx.Err() != nil {
			return
		}
		t.logWarn(context.Background(), "stdio MCP command restart failed")
		if delay < stdioRestartMaxDelay {
			delay *= 2
			if delay > stdioRestartMaxDelay {
				delay = stdioRestartMaxDelay
			}
		}
	}
}

func (t *stdioCommandTransport) retireChild(ctx context.Context, child stdioPhysicalChild, stdin io.WriteCloser, stdout io.ReadCloser, waitDone chan struct{}) error {
	if child == nil {
		return nil
	}
	if err := closeStdioInputBounded(ctx, child, stdin); err != nil {
		cleanupErr := terminateChildAndWait(child, waitDone)
		if ctx.Err() != nil && errors.Is(err, ctx.Err()) {
			// The recovery context is canceled by stop to hand cleanup to the
			// stopping owner; a verified cleanup makes that cancellation benign.
			return cleanupErr
		}
		return errors.Join(err, cleanupErr)
	}
	_ = child.Signal(syscall.SIGTERM)
	grace := time.NewTimer(stdioChildStopGrace)
	defer grace.Stop()
	select {
	case <-waitDone:
	case <-ctx.Done():
		grace.Stop()
		// This is the internal recovery context. stop owns the caller's context
		// result and will report it if its own deadline expires.
		return terminateChildAndWait(child, waitDone)
	case <-grace.C:
		return terminateChildAndWait(child, waitDone)
	}
	cleanupCtx, cancel := context.WithTimeout(context.Background(), stdioChildStopGrace)
	defer cancel()
	return closeAndWaitChildBounded(cleanupCtx, child, waitDone)
}

func closeStdioInputBounded(ctx context.Context, child stdioPhysicalChild, stdin io.WriteCloser) error {
	if stdin == nil {
		return nil
	}
	inputCtx, cancel := context.WithTimeout(ctx, stdioChildStopGrace)
	err := child.CloseInputWithContext(inputCtx)
	cancel()
	if err == nil {
		return nil
	}
	if !errors.Is(err, context.Canceled) && !errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	_ = child.Kill()
	cleanupCtx, cleanupCancel := context.WithTimeout(context.Background(), stdioChildStopGrace)
	defer cleanupCancel()
	cleanupErr := child.CloseInputWithContext(cleanupCtx)
	if ctx.Err() != nil {
		return errors.Join(ctx.Err(), cleanupErr)
	}
	return cleanupErr
}

func closeAndWaitChildBounded(ctx context.Context, child stdioPhysicalChild, waitDone <-chan struct{}) error {
	closeErr := waitCleanupBounded(ctx, child)
	waitErr := waitDirectChildBounded(ctx, waitDone)
	return errors.Join(closeErr, waitErr)
}

func waitDirectChildBounded(ctx context.Context, waitDone <-chan struct{}) error {
	if waitDone == nil {
		return errors.New("mcpclient: stdio child direct wait unverified: wait signal unavailable")
	}
	select {
	case <-waitDone:
		return nil
	case <-ctx.Done():
		return fmt.Errorf("mcpclient: stdio child direct wait unverified: %w", ctx.Err())
	}
}

func terminateChildAndWait(child stdioPhysicalChild, waitDone <-chan struct{}) error {
	killErr := child.Kill()
	cleanupCtx, cancel := context.WithTimeout(context.Background(), stdioChildStopGrace)
	defer cancel()
	cleanupErr := closeAndWaitChildBounded(cleanupCtx, child, waitDone)
	if cleanupErr == nil {
		return nil
	}
	return errors.Join(killErr, cleanupErr)
}

func waitCleanupBounded(ctx context.Context, child stdioPhysicalChild) error {
	cleanupCtx, cancel := context.WithTimeout(ctx, stdioChildStopGrace)
	defer cancel()
	return child.CloseWithContext(cleanupCtx)
}

func (t *stdioCommandTransport) requestShutdown(reason string, cause error) {
	if t == nil {
		return
	}
	t.mu.Lock()
	stopping := t.stopping
	t.mu.Unlock()
	if stopping {
		return
	}
	t.shutdownOnce.Do(func() {
		attrs := []any{slog.String("reason", reason), slog.String("command", t.commandLabel)}
		if cause != nil {
			attrs = append(attrs, slog.String("error", cause.Error()))
		}
		if t.shutdowner == nil {
			t.logWarn(context.Background(), "stdio MCP command failed; shutdowner unavailable", attrs...)
			return
		}
		t.logWarn(context.Background(), "stdio MCP command failed; requesting tunnel-client shutdown", attrs...)
		// An unexpected loss of stdio must fail the parent. A parent signal
		// is intentional even if the child's exit wins the stop race.
		options := []fx.ShutdownOption{fx.ExitCode(1)}
		t.mu.Lock()
		if t.signalForwarded {
			options = nil
		}
		t.mu.Unlock()
		if err := t.shutdowner.Shutdown(options...); err != nil {
			t.logWarn(context.Background(), "stdio MCP shutdown request failed", slog.String("error", err.Error()))
		}
	})
}

func (t *stdioCommandTransport) startSignalForwarding() {
	t.mu.Lock()
	cmd := t.cmd
	if cmd == nil || t.childProcess == nil || t.childProcess.PID() == 0 || t.signals != nil {
		t.mu.Unlock()
		return
	}
	signals := make(chan os.Signal, 2)
	t.signals = signals
	t.mu.Unlock()

	signal.Notify(signals, os.Interrupt, syscall.SIGTERM)
	go func() {
		for sig := range signals {
			t.forwardSignal(nil, sig)
		}
	}()
}

func (t *stdioCommandTransport) forwardSignal(cmd *exec.Cmd, sig os.Signal) {
	t.mu.Lock()
	if cmd == nil {
		cmd = t.cmd
	}
	if t.stopping {
		t.mu.Unlock()
		return
	}
	if t.recovering || !t.active {
		t.signalForwarded = true
		cancel := t.recoveryCancel
		t.mu.Unlock()
		if cancel != nil {
			cancel()
		}
		t.requestShutdown("parent signal during stdio MCP command restart", nil)
		return
	}
	if cmd != nil && cmd == t.cmd {
		// Keep signal intent and child loss ordered even if Process.Signal
		// races the child exit and fails.
		t.signalForwarded = true
		child := t.childProcess
		failed := child == nil || child.Signal(sig) != nil
		t.mu.Unlock()
		if failed {
			t.requestShutdown("parent signal after stdio MCP command exit", nil)
		}
		return
	}
	t.mu.Unlock()
}

func (t *stdioCommandTransport) stopSignalForwarding() {
	t.mu.Lock()
	signals := t.signals
	t.signals = nil
	t.mu.Unlock()
	if signals == nil {
		return
	}
	signal.Stop(signals)
	close(signals)
}

func (t *stdioCommandTransport) StdioRuntimeInfo() StdioRuntimeInfo {
	t.mu.Lock()
	defer t.mu.Unlock()

	info := StdioRuntimeInfo{
		Command: t.commandLabel,
	}
	if info.Command == "" && t.cmd != nil {
		info.Command = strings.Join(t.cmd.Args, " ")
	}
	if t.active && t.childProcess != nil {
		info.PID = t.childProcess.PID()
	}
	return info
}

func (t *stdioCommandTransport) logInfo(ctx context.Context, msg string, attrs ...any) {
	if t.logger == nil {
		return
	}
	t.lifecycleLog.enqueue(t.logger, slog.LevelInfo, msg, attrs...)
}

func (t *stdioCommandTransport) logWarn(ctx context.Context, msg string, attrs ...any) {
	if t.logger == nil {
		return
	}
	t.lifecycleLog.enqueue(t.logger, slog.LevelWarn, msg, attrs...)
}

type stdioEOFReader struct {
	reader io.Reader
	onEOF  func()
}

func (r *stdioEOFReader) Read(p []byte) (int, error) {
	if r.reader == nil {
		return 0, io.EOF
	}
	n, err := r.reader.Read(p)
	if err != nil && errors.Is(err, io.EOF) && r.onEOF != nil {
		r.onEOF()
	}
	return n, err
}

func (r *stdioEOFReader) Close() error {
	if r.reader == nil {
		return nil
	}
	if closer, ok := r.reader.(io.Closer); ok {
		return closer.Close()
	}
	return nil
}

type stdioErrWriter struct {
	writer  io.Writer
	onError func(error)
}

func (w *stdioErrWriter) Write(p []byte) (int, error) {
	if w.writer == nil {
		return 0, io.ErrClosedPipe
	}
	n, err := w.writer.Write(p)
	if err != nil && w.onError != nil {
		w.onError(err)
	}
	return n, err
}

func (w *stdioErrWriter) Close() error {
	if w.writer == nil {
		return nil
	}
	if closer, ok := w.writer.(io.Closer); ok {
		return closer.Close()
	}
	return nil
}
