package cmd

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

func Refresh(args []string) {
	args, run := queueOptions("refresh", args)
	if !run {
		return
	}
	originalArgs := append([]string(nil), args...)
	batchSize, args := parseBatchSizeFlag(args)
	force, args := parseForceFlag(args)
	if len(args) == 0 {
		fmt.Fprintf(os.Stderr, `Usage: istaryo refresh <directory> [--force] [--batch-size N]

Re-indexes only files that changed since last indexing.

Examples:
  istaryo refresh ~/code/myproject
  istaryo refresh ~/code
`)
		os.Exit(1)
	}

	targetDir, err := filepath.Abs(platform.TranslateWSLPath(args[0]))
	if err != nil {
		output.Fail("Invalid path: " + args[0])
	}

	if !platform.DirExists(targetDir) {
		output.Fail("Directory not found: " + args[0])
	}

	projectDir := platform.FindProjectDir()
	venvPython := platform.VenvPython(projectDir)
	dataDir := platform.DataDir(projectDir)

	if !platform.FileExists(venvPython) {
		output.Fail("Python venv not found — run 'istaryo setup' first")
	}
	// The refreshed directory's workspace (ADR 0072).
	pinDirectoryWorkspace(projectDir, dataDir, targetDir)

	lock := acquireOrEnqueue(dataDir, "refresh", queueArgs(originalArgs, true, nil, []string{"--batch-size"}))
	defer func() { lock.Release() }()

	envVars := []string{
		"PYTHONPATH=" + projectDir,
		"IMPRINT_DATA_DIR=" + dataDir,
	}

	// Detect projects
	detectScript := fmt.Sprintf(`
import sys, json
sys.path.insert(0, %q)
from imprint.projects import find_projects
projects = find_projects(%q)
print(json.dumps([{"name": p["name"], "path": p["path"]} for p in projects]))
`, projectDir, targetDir)

	out, err := runner.PythonOutput(venvPython, nil, "-c", detectScript)
	if err != nil {
		output.Fail("Project detection failed: " + err.Error())
	}

	var projects []struct {
		Name string `json:"name"`
		Path string `json:"path"`
	}
	if err := json.Unmarshal([]byte(out), &projects); err != nil {
		output.Fail("Cannot parse projects: " + err.Error())
	}

	if len(projects) == 0 {
		output.Fail("No projects found in " + targetDir)
	}

	pyArgs := []string{"-m", "imprint.cli_refresh"}
	if force {
		pyArgs = append(pyArgs, "--force")
	}
	if batchSize > 0 {
		pyArgs = append(pyArgs, "--batch-size", strconv.Itoa(batchSize))
	}
	pyArgs = append(pyArgs, targetDir)
	for _, p := range projects {
		pyArgs = append(pyArgs, p.Path+":"+p.Name)
	}

	cmd := runner.Python(venvPython, pyArgs, envVars...)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Stdin = os.Stdin
	if err := runWithOcrRepair(cmd, &lock); err != nil {
		output.Fail("Refresh failed: " + err.Error())
	}
}
