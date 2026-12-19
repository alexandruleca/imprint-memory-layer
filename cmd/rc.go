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
       istaryo rc pair [--relay <url>]
       istaryo rc controllers
       istaryo rc revoke <controller>
  Lists this folder's sessions and their remote-control switches, turns one on or off,
  or starts a hosted session with its switch on (cursor, grok or opencode).
  pair shows a QR code for a phone's browser and asks for the code it shows: that browser
  then controls this device. controllers lists them; revoke ends one at once.`

// parseRC checks `istaryo rc` arguments before Python runs.
// A bare `rc` lists; on and off take an optional session; start takes a client and an optional folder;
// pair takes an optional --relay; controllers takes nothing; revoke takes a controller.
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
	case "pair":
		if len(args) == 1 || (len(args) == 3 && args[1] == "--relay" && args[2] != "") {
			return nil
		}
		return fmt.Errorf("%s", rcUsage)
	case "controllers":
		if len(args) > 1 {
			return fmt.Errorf("%s", rcUsage)
		}
		return nil
	case "revoke":
		if len(args) != 2 {
			return fmt.Errorf("%s", rcUsage)
		}
		return nil
	default:
		return fmt.Errorf("%s", rcUsage)
	}
}

// RC lists and sets each session's remote-control switch, starts a hosted
// session with its switch on (ADR 0509), and pairs, lists and revokes the
// browsers that control this device (ADR 0510). Implemented by imprint.cli_rc.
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
