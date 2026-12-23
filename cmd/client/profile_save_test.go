package main

import (
	"github.com/stretchr/testify/require"
	"os"
	"path/filepath"
	"testing"
)

func TestP13ProfileImport(t *testing.T) {
	home := t.TempDir()
	env := map[string]string{"HOME": home}
	dir := filepath.Join(home, "profiles")
	source := filepath.Join(home, "input.yaml")
	dest := filepath.Join(dir, "demo.yaml")
	run := func(extra ...string) (string, error) {
		args := []string{"profiles", "--profile-dir", dir, "add", "demo", "--from-file", source}
		out, stderr, err := executeProfilesCommand(t, env, append(args, extra...)...)
		return out + stderr, err
	}
	original := []byte("config_version: 1\ncontrol_plane:\n  tunnel_id: tunnel_0123456789abcdef0123456789abcdef\n  api_key: env:SYNTHETIC_KEY\nmcp:\n  commands:\n    - channel: main\n      command: terminal-toolkit --headless\n")
	require.NoError(t, os.WriteFile(source, original, 0600))
	out, err := run("--dry-run")
	require.NoError(t, err)
	require.Contains(t, out, "config_version=1")
	require.NotContains(t, out, "SYNTHETIC_KEY")
	require.NoDirExists(t, dir)
	_, err = run()
	require.NoError(t, err)
	_, err = run("--dry-run")
	require.ErrorContains(t, err, "already exists")
	require.NoError(t, os.WriteFile(source, []byte("config_version: SYNTHETIC_SECRET"), 0600))
	out, err = run("--force")
	require.Error(t, err)
	require.NotContains(t, out+err.Error(), "SYNTHETIC_SECRET")
	require.NoFileExists(t, dest+".bak")
	next := []byte("config_version: 2" + string(original[len("config_version: 1"):]))
	require.NoError(t, os.WriteFile(source, next, 0600))
	out, err = run("--force", "--dry-run")
	require.NoError(t, err)
	require.Contains(t, out, "config_version=2")
	require.NoFileExists(t, dest+".bak")
	_, err = run("--force")
	require.NoError(t, err)
	require.NoError(t, os.WriteFile(source, original, 0600))
	_, err = run("--force")
	require.ErrorContains(t, err, "archive")
	for path, want := range map[string][]byte{dest: next, dest + ".bak": original, source: original} {
		got, err := os.ReadFile(path)
		require.NoError(t, err)
		require.Equal(t, want, got)
	}
}

func TestP13InitDryRun(t *testing.T) {
	home := t.TempDir()
	dir := filepath.Join(home, "profiles")
	out, stderr, err := executeCommand(t, map[string]string{"HOME": home}, "init", "--dry-run", "--profile", "demo", "--profile-dir", dir, "--tunnel-id", "tunnel_0123456789abcdef0123456789abcdef", "--mcp-server-url", "http://127.0.0.1:3001/mcp")
	require.NoError(t, err, stderr)
	require.Contains(t, out, "No files written")
	require.NoDirExists(t, dir)
}
