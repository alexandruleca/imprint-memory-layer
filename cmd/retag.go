package cmd

import (
	"os"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

func Retag(args []string) {
	args, run := queueOptions("retag", args)
	if !run {
		return
	}
	projectDir := platform.FindProjectDir()
	venvPython := platform.VenvPython(projectDir)
	dataDir := platform.DataDir(projectDir)

	if !platform.FileExists(venvPython) {
		output.Fail("Python venv not found — run 'istaryo setup' first")
	}

	lock := acquireOrEnqueue(dataDir, "retag", args)
	defer lock.Release()

	pyArgs := []string{"-m", "imprint.cli_retag"}
	pyArgs = append(pyArgs, args...)

	cmd := runner.Python(venvPython, pyArgs,
		"PYTHONPATH="+projectDir,
		"IMPRINT_DATA_DIR="+dataDir,
	)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Stdin = os.Stdin

	cmd.Run()
}
