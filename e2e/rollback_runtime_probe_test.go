package e2e_test

import (
	"os"
	"path/filepath"
	"testing"
)

func TestRollbackExistingRuntimeReadiness(t *testing.T) {
	previous := os.Getenv("L7_PREVIOUS")
	current := os.Getenv("L7_CURRENT")
	if single := os.Getenv("L7_PROBE_BINARY"); single != "" {
		previous, current = single, single
	}
	if previous == "" && current == "" {
		return // External rehearsal artifacts are supplied by the specialist runner.
	}
	if previous == "" || current == "" {
		t.Fatal("both rollback runtime paths are required")
	}
	for _, candidate := range []struct{ label, path string }{{"previous", previous}, {"current", current}} {
		t.Run(candidate.label, func(t *testing.T) {
			controlPlane, mcpServer := newRuntimeArtifactMocks(t)
			healthFile := filepath.Join(t.TempDir(), "health.url")
			args := runtimeArtifactArgs(controlPlane, mcpServer, healthFile)
			if os.Getenv("L7_FAIL_START") == "1" {
				args = append(args, "--l7-invalid-startup-flag")
			}
			proc := startRuntimeArtifact(t, candidate.path, args...)
			base := waitForRuntimeArtifactHealthURL(t, proc, healthFile)
			waitForRuntimeArtifactIdle(t, proc, controlPlane)
			assertRuntimeArtifactHealthSurface(t, proc, base, runtimeArtifactMCPReadySignal, runtimeArtifactOAuthReadySignal)
			assertRuntimeArtifactToolCall(t, controlPlane, mcpServer)
			_ = proc.stop()
		})
	}
}
