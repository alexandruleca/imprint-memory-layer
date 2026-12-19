// Package hooks builds portable commands invoking a Python hook entry point.
package hooks

import (
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
)

type Paths struct {
	ProjectDir string
	VenvPython string
	DataDir    string
}

func quote(value string) string {
	if runtime.GOOS == "windows" {
		return `"` + strings.ReplaceAll(value, `"`, `\"`) + `"`
	}
	return "'" + strings.ReplaceAll(value, "'", "'\"'\"'") + "'"
}

func command(bp Paths, action string) string {
	return quote(bp.VenvPython) + " " + quote(filepath.Join(bp.ProjectDir, "imprint", "hook_entry.py")) +
		" " + action + " " + quote(bp.DataDir)
}

// powershellCommand is a hook command for a client that runs command hooks
// in PowerShell on Windows and in sh or bash elsewhere: GitHub Copilot, and
// Cursor, which pipes the payload into the command inside a PowerShell
// script block (ADR 0236). PowerShell needs the call operator to run a quoted
// path; elsewhere the command is the one every other client gets.
func powershellCommand(bp Paths, action string) string {
	if runtime.GOOS != "windows" {
		return command(bp, action)
	}
	quote := func(value string) string { return "'" + strings.ReplaceAll(value, "'", "''") + "'" }
	return "& " + quote(bp.VenvPython) + " " + quote(filepath.Join(bp.ProjectDir, "imprint", "hook_entry.py")) +
		" " + action + " " + quote(bp.DataDir)
}

// Copilot reads a SessionStart hook's context from top-level
// additionalContext; its Stop payload is Claude Code's (ADR 0057).
func CopilotSessionStartCommand(bp Paths) string {
	return powershellCommand(bp, "copilot-session-start")
}
func CopilotStopCommand(bp Paths) string { return powershellCommand(bp, "stop") }

func StopCommand(bp Paths) string               { return command(bp, "stop") }
func PreCompactCommand(bp Paths) string         { return command(bp, "pre-compact") }
func SessionStartCommand(bp Paths) string       { return command(bp, "session-start") }
func PostSearchSentinelCommand(bp Paths) string { return command(bp, "post-search") }
func PreReadGateCommand(bp Paths) string        { return command(bp, "pre-read") }

// PermissionRequestCommand offers Claude Code's permission prompts and
// questions to the dashboard and waits beside the terminal's dialog for the
// person's answer (ADR 0249). PermissionRequestTimeout is Claude Code's
// limit for it, a minute beyond the hook's own wait.
func PermissionRequestCommand(bp Paths) string { return command(bp, "permission-request") }

const PermissionRequestTimeout = 3660

// Cursor's hooks (ADR 0236). Outside Windows each is byte for byte the
// command Claude Code gets for the same action, so Cursor, which also runs
// Claude Code's hooks, drops Claude Code's copy as a duplicate. The hook
// answers in Cursor's shape when the payload is Cursor's.
func CursorSessionStartCommand(bp Paths) string { return powershellCommand(bp, "session-start") }
func CursorPreCompactCommand(bp Paths) string   { return powershellCommand(bp, "pre-compact") }
func CursorPostSearchCommand(bp Paths) string   { return powershellCommand(bp, "post-search") }
func CursorStopCommand(bp Paths) string         { return powershellCommand(bp, "stop") }

// CursorApprovalCommand offers a shell or MCP call Cursor will ask about to
// the dashboard, which may refuse it, for CursorApprovalTimeout less five
// seconds before Cursor's own prompt shows (ADR 0277). Cursor's hook gate
// cannot approve, so Allow stays in the terminal; a hook past its timeout is
// stopped and Cursor asks as without it.
func CursorApprovalCommand(bp Paths) string { return powershellCommand(bp, "cursor-approval") }

const CursorApprovalTimeout = 15

// CursorPostReadCommand reminds a Cursor session that reads before searching
// Imprint, after the read (ADR 0142): Cursor's preToolUse can only allow or deny.
func CursorPostReadCommand(bp Paths) string { return powershellCommand(bp, "cursor-post-read") }

// PromptNoticesCommand prints, on each prompt, what the conversation's
// Istaryo server prepared for it (ADR 0212): a shell script sourced in the
// hook's own shell (sh, or Git Bash on Windows) rather than Python, so a
// prompt starts no other process when nothing waits. Forward slashes keep
// Git Bash from searching PATH for a Windows path. Without the script it does
// nothing: a shell that cannot read it exits 2, which before a prompt or a
// call means that the hook refuses it.
func PromptNoticesCommand(bp Paths) string { return sourcedNotices(bp, "") }

// ToolNoticesCommand is the same script for the events around a tool call:
// PostToolUse and PostToolUseFailure print the notice, so a working agent
// hears the person's comment mid-turn (ADR 0240), and PreToolUse tells
// Cursor's or Grok's Istaryo server which conversation calls it (ADR 0475).
// The three clients get one text for an event, since Cursor and Grok also run
// Claude Code's hooks and run a command they know from both once.
func ToolNoticesCommand(bp Paths, event string) string {
	return sourcedNotices(bp, "IMPRINT_NOTICE_EVENT="+event+" ")
}

func sourcedNotices(bp Paths, event string) string {
	script := quote(filepath.ToSlash(filepath.Join(bp.ProjectDir, "imprint", "prompt_notices.sh")))
	return "[ ! -f " + script + " ] || IMPRINT_PROMPT_DATA=" + quote(filepath.ToSlash(bp.DataDir)) + " " + event + ". " + script
}

// Codex runs a hook in the user's login shell ($SHELL -lc) and, on native
// Windows, as powershell -NoProfile -Command, where a quoted path needs the
// call operator (ADR 0475).
func CodexSessionStartCommand(bp Paths) string { return powershellCommand(bp, "session-start") }
func CodexStopCommand(bp Paths) string         { return powershellCommand(bp, "stop") }

// CodexPermissionRequestCommand offers an approval request of a Codex
// session in a terminal to the dashboard, which may allow or deny it, for
// CodexPermissionRequestTimeout less five seconds before Codex's own prompt
// shows (ADR 0515). Codex runs the hook before its prompt and waits for it;
// a hook past its timeout is stopped and Codex asks as without it.
func CodexPermissionRequestCommand(bp Paths) string {
	return powershellCommand(bp, "codex-permission-request")
}

const CodexPermissionRequestTimeout = 20

// CodexNoticesCommand prints the same notice to a Codex session, for event
// (PostToolUse or UserPromptSubmit), as the WSL bridge does (ADR 0275). The
// login shell need not be a POSIX shell, so the script runs in sh rather than
// being sourced. On native Windows it is empty: PowerShell alone takes half a
// second to start, after every tool call, so there CodexNoticesCall stands in
// for it (ADR 0475).
func CodexNoticesCommand(bp Paths, event string) string {
	if runtime.GOOS == "windows" {
		return ""
	}
	return "sh " + quote(filepath.Join(bp.ProjectDir, "imprint", "prompt_notices.sh")) + " " + quote(bp.DataDir) + " " + event
}

// CodexNoticesCall is the hook that asks the session's own Istaryo server for
// the notice, which starts nothing. The server answers it before its tools
// do, so no agent is shown the action (imprint/server.py, _HookCall). Only a
// Codex that CodexTakesServerCalls may find it in its hooks file.
func CodexNoticesCall(event string) map[string]any {
	return map[string]any{"type": "mcp_tool", "server": "imprint", "tool": "tasks",
		"input": map[string]any{"action": "hook", "event": event, "session": "${session_id}"}}
}

// CodexTakesServerCalls says whether the Codex that answers `codex --version`
// with said knows hooks that call an MCP server, which came with 0.148.0. One
// that does not refuses the whole hooks file, the person's own hooks included,
// so an answer that names no version counts as an old Codex.
func CodexTakesServerCalls(said string) bool {
	found := codexVersion.FindStringSubmatch(said)
	if found == nil {
		return false
	}
	major, _ := strconv.Atoi(found[1])
	minor, _ := strconv.Atoi(found[2])
	released := found[3] != "0-"
	return major > 0 || minor > 148 || minor == 148 && released
}

// The last group tells 0.148.0 from its alphas, not all of which know them.
var codexVersion = regexp.MustCompile(`\b(\d{1,6})\.(\d{1,6})\.(\d+-?)`)
