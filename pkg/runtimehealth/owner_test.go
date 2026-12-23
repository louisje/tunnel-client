package runtimehealth

import (
	"context"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.uber.org/fx"

	"github.com/openai/tunnel-client/pkg/healthurl"
	"github.com/openai/tunnel-client/pkg/metrics"
	"github.com/openai/tunnel-client/pkg/runtimeconfig"
)

// Run only the health module, never the control-plane poller or tunnel.
func TestHealthOwnerLifecycle(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("Linux Unix socket acceptance")
	}
	if os.Getenv("TEST_HEALTH_CHILD") == "yes" {
		dir, err := os.Getwd()
		require.NoError(t, err)
		require.Equal(t, os.TempDir(), dir)
		require.Equal(t, os.Getenv("HOME"), dir)
		meter := sdkmetric.NewMeterProvider()
		defer func() { _ = meter.Shutdown(context.Background()) }()
		var service Service
		cfg := &runtimeconfig.HealthConfig{UnixSocket: filepath.Join(dir, "health.sock"), URLFile: filepath.Join(dir, "health.url")}
		app := fx.New(fx.NopLogger, Module,
			fx.Supply(meter, cfg, slog.New(slog.NewTextHandler(io.Discard, nil))),
			fx.Provide(func() metrics.MetricsExporter { return http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}) }),
			fx.Populate(&service))
		require.NoError(t, app.Start(t.Context()))
		_, err = io.Copy(io.Discard, os.Stdin)
		require.NoError(t, err)
		ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
		defer cancel()
		require.NoError(t, app.Stop(ctx))
		return
	}

	dir := t.TempDir()
	resolved, err := filepath.EvalSymlinks(dir)
	require.NoError(t, err)
	require.Equal(t, dir, resolved)
	socket := filepath.Join(dir, "health.sock")
	urlFile := filepath.Join(dir, "health.url")
	target, err := healthurl.Parse(healthurl.BuildUnixBaseURL(socket))
	require.NoError(t, err)
	require.Equal(t, socket, target.UnixSocketPath)
	client, err := target.HTTPClient(time.Second)
	require.NoError(t, err)
	defer client.CloseIdleConnections()
	ready := func() bool {
		for _, path := range []string{"/healthz", "/readyz"} {
			resp, err := client.Get(target.RequestURL(path))
			if err != nil {
				return false
			}
			_ = resp.Body.Close()
			if resp.StatusCode != http.StatusOK {
				return false
			}
		}
		return true
	}
	binary, err := os.Executable()
	require.NoError(t, err)
	launch := func() (*exec.Cmd, io.WriteCloser) {
		cmd := exec.CommandContext(t.Context(), binary, "-test.run=^TestHealthOwnerLifecycle$")
		cmd.Dir = dir
		cmd.Env = []string{"TEST_HEALTH_CHILD=yes", "HOME=" + dir, "TMPDIR=" + dir, "XDG_CONFIG_HOME=" + dir, "XDG_CACHE_HOME=" + dir, "XDG_RUNTIME_DIR=" + dir}
		cmd.Stderr = os.Stderr
		cmd.Stdout = os.Stdout
		pipe, err := cmd.StdinPipe()
		require.NoError(t, err)
		require.NoError(t, cmd.Start())
		t.Cleanup(func() {
			if cmd.ProcessState == nil {
				_ = cmd.Process.Kill()
				_ = cmd.Wait()
			}
		})
		require.Eventually(t, ready, 5*time.Second, 25*time.Millisecond)
		return cmd, pipe
	}
	require.False(t, ready())
	first, pipe := launch()
	contents, err := os.ReadFile(urlFile)
	require.NoError(t, err)
	require.Equal(t, healthurl.BuildUnixBaseURL(socket), string(contents))
	duplicate, err := listenHealth(&runtimeconfig.HealthConfig{UnixSocket: socket})
	if duplicate != nil {
		_ = duplicate.Close()
	}
	require.ErrorContains(t, err, "already accepting connections")
	require.True(t, ready())
	t.Log("healthz and readyz OK, duplicate bind rejected, owner still ready")
	require.NoError(t, pipe.Close())
	require.NoError(t, first.Wait())
	require.NoFileExists(t, urlFile)
	require.NoFileExists(t, socket)
	require.False(t, ready())
	second, _ := launch()
	require.NoError(t, second.Process.Kill())
	require.Error(t, second.Wait())
	require.False(t, ready())
	recovered, pipe := launch()
	require.NoError(t, pipe.Close())
	require.NoError(t, recovered.Wait())
	require.NoFileExists(t, urlFile)
	require.NoFileExists(t, socket)
	t.Log("normal stop, owned process crash, manual restart and final cleanup verified")
}
