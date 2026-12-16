package cmd

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"time"

	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

// SetupCursor wires the Imprint MCP server, rule and hooks into Cursor's
// ~/.cursor, which the Cursor app and Cursor CLI both read, on Windows, macOS
// and Linux; Cursor CLI creates the folder too. The hooks (ADR 0236):
// sessionStart, preCompact, postToolUse after an Imprint search (the
// sentinel) and after Read|Grep (the read reminder, ADR 0142), stop and
// sessionEnd, which learn the conversation from the transcript Cursor names,
// and the notice hooks around tool calls (ADR 0464).
// Cursor also runs Claude Code's hooks; outside Windows Imprint's commands
// for both are the same, so Cursor drops Claude Code's copies, and the hook
// lets one of two answer an event where they differ.
func SetupCursor(backend func() backendPaths) {
	cursorDir := platform.CursorConfigDir()
	if !platform.DirExists(cursorDir) {
		output.Warn("Cursor config dir not found: " + cursorDir + " — install Cursor or Cursor CLI first (https://cursor.com). Skipping.")
		return
	}
	output.Success("Cursor config dir found: " + cursorDir)
	setupHostsRan++

	bp := backend()

	// Step: register MCP server globally in ~/.cursor/mcp.json.
	mcpPath := platform.CursorMCPPath()
	output.Info("Checking Cursor MCP registration...")
	env := cursorSessionEnv()
	env["PYTHONPATH"] = bp.ProjectDir
	env["IMPRINT_DATA_DIR"] = bp.DataDir
	spec := map[string]any{
		"command": bp.VenvPython,
		"args":    mcpServerArgs(),
		"env":     env,
	}
	added, err := jsonutil.EnsureMCPServer(mcpPath, "imprint", spec)
	if err != nil {
		output.Fail("Could not update " + mcpPath + ": " + err.Error())
	} else if added {
		output.Success("Registered imprint MCP server in " + mcpPath)
	} else {
		output.Skip("imprint MCP server already registered in " + mcpPath)
	}

	// Step: install the always-on usage rule.
	rulePath := platform.CursorRulePath()
	if err := os.MkdirAll(filepath.Dir(rulePath), 0755); err != nil {
		output.Fail("Could not create " + filepath.Dir(rulePath) + ": " + err.Error())
	}
	output.Info("Checking Cursor rule...")
	rule := rulesFor("cursor", bp.DataDir)
	if existing, err := os.ReadFile(rulePath); err == nil && string(existing) == rule {
		output.Skip("Cursor rule already up to date at " + rulePath)
	} else {
		if err := os.WriteFile(rulePath, []byte(rule), 0644); err != nil {
			output.Fail("Could not write " + rulePath + ": " + err.Error())
		} else {
			output.Success("Wrote Cursor rule to " + rulePath)
		}
	}
	// Setup wrote this file whole until ADR 0446; left there, Cursor would
	// load the rule twice.
	if former := platform.CursorFormerRulePath(); platform.FileExists(rulePath) {
		if err := retireFormerCursorRule(former); err != nil {
			output.Warn("Could not remove the Cursor rule's former copy at " + former + ": " + err.Error())
		}
	}

	// Step: wire hooks. Cursor's hooks.json schema: {version:1, hooks:{event:[{command, matcher?}]}}.
	// MCP-tool matchers use "MCP:<tool_name>" syntax; we match on the unqualified tool
	// name (`search`) since Cursor strips the server prefix.
	hooksPath := platform.CursorHooksPath()
	output.Info("Checking Cursor hooks...")
	hp := hooks.Paths{ProjectDir: bp.ProjectDir, VenvPython: bp.VenvPython, DataDir: bp.DataDir}
	cursorHooks := cursorHookSet(hp)
	// The read gate that refused reads (exit 2) is gone; drop its preToolUse entry.
	if removed, err := jsonutil.RemoveOwnedCursorHooks(hooksPath, "preToolUse", hooks.ToolNoticesCommand(hp, "PreToolUse")); err != nil {
		output.Fail("Could not remove the old preToolUse hook: " + err.Error())
	} else if removed > 0 {
		output.Success("Removed the old preToolUse read gate")
	}
	hooksOK := 0
	for _, h := range cursorHooks {
		if err := jsonutil.SetOwnedCursorHook(hooksPath, h.event, h.matcher, h.command, h.timeout); err != nil {
			output.Fail("Could not set " + h.event + " hook: " + err.Error())
		} else {
			label := h.event
			if h.matcher != "" {
				label += "(" + h.matcher + ")"
			}
			output.Success("Configured " + label + " hook")
			hooksOK++
		}
	}

	output.Header("═══ Istaryo → Cursor setup complete ═══")
	venvPythonVer, _ := runner.RunCapture(bp.VenvPython, "--version")
	if venvPythonVer != "" {
		output.Info("Python:     " + venvPythonVer + " (" + bp.VenvPython + ")")
	}
	output.Info("Data:       " + bp.DataDir)
	output.Info("MCP config: " + mcpPath)
	output.Info("Rule:       " + rulePath)
	if hooksOK > 0 {
		output.Info("Hooks:      " + hooksPath)
	}
	output.Info("Next steps:")
	output.Info("  1. Restart Cursor to pick up the new MCP server + hooks")
	output.Info("  2. In Cursor settings, verify the 'imprint' MCP server is listed")
	output.Info("  3. Use 'istaryo ingest <dir>' to index your project directories")
}

// cursorSessionEnv is the env that Imprint's Cursor MCP entries forward from
// the session, natively and in a WSL profile (ADR 0264). Cursor CLI starts
// stdio servers with a reduced environment, so the Dispatcher's workspace pin
// and run marker reach the server only through these references. Cursor
// leaves a reference to an unset variable as written. The server treats that
// value as unset (imprint/session_env.py).
func cursorSessionEnv() map[string]any {
	return map[string]any{
		"IMPRINT_WORKSPACE":    "${env:IMPRINT_WORKSPACE}",
		"IMPRINT_DISPATCH_RUN": "${env:IMPRINT_DISPATCH_RUN}",
	}
}

type cursorHook struct {
	event, matcher, command string
	timeout                 int // seconds Cursor gives the hook; 0 leaves Cursor's own
}

// cursorHookSet is what Imprint registers in Cursor's hooks.json (ADR 0236).
// Cursor's preCompact is observational (it cannot block), so the hook nudges
// the user to save context; stop fires after each interactive turn and
// sessionEnd when a session ends, print mode included. beforeShellExecution
// and beforeMCPExecution run before Cursor's own prompt, which waits for them.
// The notice hooks need a shell, so Windows, where Cursor runs hooks in
// PowerShell, has none (ADR 0464).
func cursorHookSet(hp hooks.Paths) []cursorHook {
	set := []cursorHook{
		{"sessionStart", "", hooks.CursorSessionStartCommand(hp), 0},
		{"preCompact", "", hooks.CursorPreCompactCommand(hp), 0},
		{"postToolUse", "MCP:search", hooks.CursorPostSearchCommand(hp), 0},
		// A read before any Imprint search gets one reminder, never a refusal (ADR 0142).
		{"postToolUse", "Read|Grep", hooks.CursorPostReadCommand(hp), 0},
		{"stop", "", hooks.CursorStopCommand(hp), 0},
		{"sessionEnd", "", hooks.CursorStopCommand(hp), 0},
		// A shell or MCP call Cursor will ask about waits briefly for the
		// dashboard's Deny before Cursor's own prompt (ADR 0277).
		{"beforeShellExecution", "", hooks.CursorApprovalCommand(hp), hooks.CursorApprovalTimeout},
		{"beforeMCPExecution", "", hooks.CursorApprovalCommand(hp), hooks.CursorApprovalTimeout},
	}
	if runtime.GOOS != "windows" {
		for _, h := range cursorNoticeHooks {
			set = append(set, cursorHook{h.event, h.matcher, hooks.ToolNoticesCommand(hp, h.action), h.timeout})
		}
	}
	return set
}

// cursorNoticeHooks are Cursor's notice hooks, each with the event the script
// is told, natively and in a WSL profile: after every call that succeeds, and
// before an MCP tool, where the script leaves other servers' calls alone.
// None after a failed call: Cursor reports a call it refused as one and drops
// what the hook says.
var cursorNoticeHooks = []wslHook{
	{"postToolUse", "", "PostToolUse", 5, false},
	{"preToolUse", "^MCP:", "PreToolUse", 5, false},
}

// retireFormerCursorRule takes file, where setup wrote Cursor's rule before
// ADR 0446, out of Cursor's reach. Only the text this release writes is
// deleted: anything else, an earlier release's or the person's, becomes a
// backup beside it, which neither Cursor nor Grok reads.
func retireFormerCursorRule(file string) error {
	content, err := os.ReadFile(file)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	if text := string(content); text == instructions.CursorRule || text == instructions.Rule("cursor", false) {
		if err := os.Remove(file); err != nil {
			return err
		}
		output.Success("Removed the Cursor rule's former copy at " + file)
		return nil
	}
	backup := fmt.Sprintf("%s.imprint-%d.bak", file, time.Now().UnixNano())
	if err := os.Rename(file, backup); err != nil {
		return err
	}
	output.Warn("Moved " + file + " to " + backup + ": Istaryo's Cursor rule has another place now, and this one was not the text this release writes")
	return nil
}
