package cmd

import (
	"fmt"
	"os"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

const rcUsage = `Usage: istaryo rc
       istaryo rc on|off [session]
       istaryo rc start <client> [folder]
  Lists this folder's sessions and their remote-control switches, turns one on or off,
  or opens New session on your dashboard with the client (cursor, grok or opencode),
  this folder and remote control filled in, for you to start.`

// parseRC checks `istaryo rc` arguments before Python runs.
// A bare `rc` lists; on and off take an optional session; start takes a client and an optional folder.
func parseRC(args []string) error {
	if len(args) == 0 {
		return nil
	}
	switch args[0] {
	case "-h", "--help":
		if len(args) > 1 {
			return fmt.Errorf("%s", rcUsage)
		}
		return nil
	case "on", "off":
		if len(args) > 2 {
			return fmt.Errorf("%s", rcUsage)
		}
		return nil
	case "start":
		if len(args) < 2 || len(args) > 3 {
			return fmt.Errorf("%s", rcUsage)
		}
		return nil
	default:
		return fmt.Errorf("%s", rcUsage)
	}
}

// RC lists and sets each session's remote-control switch (ADR 0509), and fills
// in New session on the person's dashboard for them to start (ADR 0512).
// Implemented by imprint.cli_rc.
func RC(args []string) {
	if err := parseRC(args); err != nil {
		output.Fail(err.Error())
	}
	projectDir := platform.FindProjectDir()
	venvPython := platform.VenvPython(projectDir)
	if !platform.FileExists(venvPython) {
		output.Fail("Python venv not found — run 'istaryo setup' first")
	}
	child := runner.Python(venvPython, append([]string{"-m", "imprint.cli_rc"}, args...),
		"PYTHONPATH="+projectDir, "IMPRINT_DATA_DIR="+platform.DataDir(projectDir))
	child.Stdout, child.Stderr, child.Stdin = os.Stdout, os.Stderr, os.Stdin
	if err := child.Run(); err != nil {
		if exit, ok := err.(interface{ ExitCode() int }); ok && exit.ExitCode() > 0 {
			os.Exit(exit.ExitCode())
		}
		output.Fail("istaryo rc failed: " + err.Error())
	}
}
