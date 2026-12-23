package main

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/openai/tunnel-client/pkg/localfiles"
	"gopkg.in/yaml.v3"
)

// Import the validated bytes verbatim: v1 and unversioned files must not
// silently acquire v2 semantics. Report only schema metadata, never values.
func reportProfilePlan(w io.Writer, name string, data []byte) error {
	var header struct {
		Version *int `yaml:"config_version"`
	}
	if err := yaml.Unmarshal(data, &header); err != nil {
		return fmt.Errorf("invalid profile header")
	}
	schema := "legacy"
	if header.Version != nil {
		schema = fmt.Sprint(*header.Version)
	}
	_, err := fmt.Fprintf(w, "Dry run: profile %s, config_version=%s preserved. No files written. Use doctor --profile after saving.\n", name, schema)
	return err
}

func writeProfileFile(path, dir string, data []byte, force, dryRun bool) error {
	if !dryRun {
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return err
		}
	}
	root, err := os.OpenRoot(dir)
	if dryRun && os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	defer func() { _ = root.Close() }()
	return saveProfile(root, filepath.Base(path), data, force, dryRun)
}

func saveProfile(root *os.Root, name string, data []byte, force, dryRun bool) error {
	info, err := root.Lstat(name)
	if os.IsNotExist(err) {
		if dryRun {
			return nil
		}
		return localfiles.WriteFile(root, name, data, false)
	}
	if err != nil {
		return err
	}
	if !info.Mode().IsRegular() {
		return fmt.Errorf("choose a regular profile file")
	}
	if !force {
		return fmt.Errorf("profile %q already exists; use another name or --force", name)
	}
	original, err := localfiles.ReadFile(root, name)
	if err != nil {
		return err
	}
	if bytes.Equal(original, data) {
		return nil
	}
	backup := name + ".bak"
	if _, err := root.Lstat(backup); !os.IsNotExist(err) {
		return fmt.Errorf("cannot create %s: archive the previous backup or choose another profile", backup)
	}
	if dryRun {
		return nil
	}
	if err := localfiles.WriteFile(root, backup, original, false); err != nil {
		return fmt.Errorf("backup failed; profile unchanged: %w", err)
	}
	if err := localfiles.ReplaceFile(root, name, data); err != nil {
		return fmt.Errorf("replacement failed; original preserved in %s: %w", backup, err)
	}
	return nil
}
