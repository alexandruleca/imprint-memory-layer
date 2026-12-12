package cmd

import (
	"os"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

// Artifacts lists, shows, opens, exports and deletes the workspace's
// Artifacts (ADR 0406), implemented by imprint.cli_artifacts: `imprint
// artifacts --help` lists the commands. Agents publish Artifacts through
// MCP; the command line has no create or publish.
func Artifacts(args []string) {
	projectDir := platform.FindProjectDir()
	venvPython := platform.VenvPython(projectDir)
	if !platform.FileExists(venvPython) {
		output.Fail("Python venv not found — run 'imprint setup' first")
	}
	child := runner.CommandWithEnv(venvPython, append([]string{"-m", "imprint.cli_artifacts"}, args...),
		"PYTHONPATH="+projectDir, "IMPRINT_DATA_DIR="+platform.DataDir(projectDir))
	child.Stdout, child.Stderr, child.Stdin = os.Stdout, os.Stderr, os.Stdin
	if err := child.Run(); err != nil {
		if exit, ok := err.(interface{ ExitCode() int }); ok && exit.ExitCode() > 0 {
			os.Exit(exit.ExitCode())
		}
		output.Fail("imprint artifacts failed: " + err.Error())
	}
}
