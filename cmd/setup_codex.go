package cmd

import (
	"os"
	"path/filepath"
	"sync"

	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
	"github.com/hunter/imprint/internal/tomlutil"
)

// SetupCodex registers the shared Codex MCP profile, a managed AGENTS block,
// and lifecycle and notice hooks. Hosts must trust hooks before they run.
// See docs/integrations.md.
func SetupCodex(backend func() backendPaths) {
	codexPath := platform.CodexConfigPath()
	codexDir := filepath.Dir(codexPath)
	if !platform.DirExists(codexDir) {
		output.Warn("Codex config dir not found: " + codexDir + " — install the Codex CLI first (https://developers.openai.com/codex). Skipping.")
		return
	}
	output.Success("Codex config dir found: " + codexDir)
	setupHostsRan++

	bp := backend()

	// Step 1: MCP server registration.
	output.Info("Checking Codex MCP registration...")
	// Codex starts stdio MCP servers with a short default env allowlist, so
	// Dispatched runs must name the session pins in env_vars or the server
	// would miss IMPRINT_DISPATCH_RUN and get the core tool list (T-y91xj).
	spec := map[string]any{
		"command": bp.VenvPython,
		"args":    mcpServerArgs(),
		"env": map[string]any{
			"PYTHONPATH":       bp.ProjectDir,
			"IMPRINT_DATA_DIR": bp.DataDir,
		},
		"env_vars": []any{"IMPRINT_WORKSPACE", "IMPRINT_DISPATCH_RUN", "IMPRINT_DISPATCH_DEADLINE"},
	}
	added, err := tomlutil.EnsureMCPServer(codexPath, "imprint", spec)
	if err != nil {
		output.Fail("Could not update " + codexPath + ": " + err.Error())
	} else if added {
		output.Success("Registered imprint MCP server in " + codexPath)
	} else {
		output.Skip("imprint MCP server already registered in " + codexPath)
	}

	// Step 2: write the managed rule block into ~/.codex/AGENTS.md.
	agentsPath := platform.CodexAgentsPath()
	output.Info("Checking Codex AGENTS.md...")
	existing := ""
	if data, readErr := os.ReadFile(agentsPath); readErr == nil {
		existing = string(data)
	}
	managed := instructions.MarkerStart + "\n" + rulesFor("codex", bp.DataDir) + instructions.MarkerEnd + "\n"
	updated := instructions.MergeManaged(existing, managed)
	if updated == existing {
		output.Skip("Codex AGENTS.md already up to date at " + agentsPath)
	} else {
		if err := os.MkdirAll(filepath.Dir(agentsPath), 0755); err != nil {
			output.Fail("Could not create " + filepath.Dir(agentsPath) + ": " + err.Error())
		} else if err := os.WriteFile(agentsPath, []byte(updated), 0644); err != nil {
			output.Fail("Could not write " + agentsPath + ": " + err.Error())
		} else {
			output.Success("Wrote Codex AGENTS.md to " + agentsPath)
		}
	}

	// Step 4: hooks.json: SessionStart and Stop, the notice hooks after each
	// tool call and on each prompt (ADR 0275), and PermissionRequest (ADR
	// 0515). The Read|Grep gate and the search sentinel are Claude Code's;
	// Codex relies on the AGENTS.md rule.
	hooksPath := platform.CodexHooksPath()
	hp := hooks.Paths{ProjectDir: bp.ProjectDir, VenvPython: bp.VenvPython, DataDir: bp.DataDir}
	writeCodexHooks(hooksPath, hp, codexTakesServerCalls)

	output.Header("═══ Istaryo → Codex setup complete ═══")
	venvPythonVer, _ := runner.RunCapture(bp.VenvPython, "--version")
	if venvPythonVer != "" {
		output.Info("Python:     " + venvPythonVer + " (" + bp.VenvPython + ")")
	}
	output.Info("Data:       " + bp.DataDir)
	output.Info("MCP config: " + codexPath)
	output.Info("Rule:       " + agentsPath)
	output.Info("Hooks:      " + hooksPath)
	output.Info("Review and trust the installed hooks in the client. This adapter installs SessionStart, Stop, the notice hooks (PostToolUse, UserPromptSubmit) and PermissionRequest, which offers a terminal session's approval requests to Istaryo's dashboard for a few seconds before Codex asks; other capabilities depend on the client version.")
	output.Info("Next steps:")
	output.Info("  1. Restart any running codex session to pick up the new MCP server + hooks")
	output.Info("  2. In codex, verify the 'imprint' MCP server is listed")
	output.Info("  3. Use 'istaryo ingest <dir>' to index your project directories")
}

// codexHooks are the hooks Imprint registers with Codex: SessionStart and
// Stop, the notice hooks after each tool call and on each prompt (ADRs
// 0275, 0475), and PermissionRequest, which offers a terminal session's
// approval requests to the dashboard before Codex asks (ADR 0515). Codex
// sends the session id its hooks receive in each MCP call's _meta, so the
// session's Imprint server names its notice file after it. A hook without a
// command is a call of that server (setCodexHook).
func codexHooks(hp hooks.Paths) []hookSpec {
	return []hookSpec{
		{"SessionStart", "startup|resume", hooks.CodexSessionStartCommand(hp), 10, false},
		{"Stop", "", hooks.CodexStopCommand(hp), 120, true},
		{"PostToolUse", "", hooks.CodexNoticesCommand(hp, "PostToolUse"), 5, false},
		{"UserPromptSubmit", "", hooks.CodexNoticesCommand(hp, "UserPromptSubmit"), 5, false},
		{"PermissionRequest", "", hooks.CodexPermissionRequestCommand(hp), hooks.CodexPermissionRequestTimeout, false},
	}
}

// codexTakesServerCalls asks the codex on PATH. One that does not answer
// counts as old: the notices then come with Istaryo's replies.
func codexTakesServerCalls() bool {
	said, err := runner.RunCapture("codex", "--version")
	return err == nil && hooks.CodexTakesServerCalls(said)
}

// setCodexHook writes one hook and reports whether Codex has it. A hook
// without a command is a call of Istaryo's server, which an older Codex must
// not find in the file, not even from an earlier setup.
func setCodexHook(hooksPath string, h hookSpec, serverCalls func() bool) (bool, error) {
	if h.command != "" {
		return true, jsonutil.SetOwnedHookWithMatcher(hooksPath, h.event, h.matcher, h.command, h.timeout, h.async)
	}
	if serverCalls() {
		return true, jsonutil.SetOwnedHook(hooksPath, h.event, h.matcher, hooks.CodexNoticesCall(h.event), h.timeout)
	}
	_, err := jsonutil.RemoveHooksMatching(hooksPath, nil)
	return false, err
}

func writeCodexHooks(hooksPath string, hp hooks.Paths, serverCalls func() bool) {
	serverCalls = sync.OnceValue(serverCalls)
	for _, h := range codexHooks(hp) {
		set, err := setCodexHook(hooksPath, h, serverCalls)
		if err != nil {
			output.Fail("Could not set " + h.event + " hook: " + err.Error())
		} else if !set {
			output.Skip("No " + h.event + " hook: it needs Codex 0.148.0 or newer, and `codex --version` names none")
		} else {
			label := h.event
			if h.matcher != "" {
				label += "(" + h.matcher + ")"
			}
			output.Success("Configured " + label + " hook")
		}
	}
}
