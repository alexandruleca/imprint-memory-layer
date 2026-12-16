package cmd

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/hunter/imprint/internal/configfile"
	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
	"github.com/hunter/imprint/internal/tomlutil"
	"github.com/pelletier/go-toml/v2"
)

// SetupGrok registers Istaryo with Grok in Grok's own files (ADR 0446): an
// MCP server in ~/.grok/config.toml, a hooks file and, while Claude Code's
// rules do not reach Grok, a rules file. Grok also reads the files Istaryo
// writes for Claude Code and Cursor, so each part is written in the form that
// makes Grok use it once: the server under the name all three share, the
// hooks as the very commands Claude Code gets, the rules only when missing.
func SetupGrok(backend func() backendPaths) {
	if !grokInstalled() {
		output.Warn("Grok not detected (no " + platform.GrokHome() + " and no grok command) — install it first (https://x.ai/cli). Skipping.")
		return
	}
	output.Success("Grok home: " + platform.GrokHome())
	setupHostsRan++

	bp := backend()
	config, rule, hooksPath := platform.GrokConfigPath(), platform.GrokRulePath(), platform.GrokHooksPath()

	output.Info("Checking Grok MCP registration...")
	env := grokSessionEnv()
	env["PYTHONPATH"] = bp.ProjectDir
	env["IMPRINT_DATA_DIR"] = bp.DataDir
	added, err := tomlutil.EnsureMCPServer(config, "imprint", grokServer(bp.VenvPython, mcpServerArgs(), env))
	if err != nil {
		output.Fail("Could not update " + config + ": " + err.Error())
	} else if added {
		output.Success("Registered imprint MCP server in " + config)
	} else {
		output.Skip("imprint MCP server already registered in " + config)
	}

	output.Info("Checking Grok hooks...")
	hp := hooks.Paths{ProjectDir: bp.ProjectDir, VenvPython: bp.VenvPython, DataDir: bp.DataDir}
	if err := configfile.Write(hooksPath, grokHooksFile(grokHooks(hp))); err != nil {
		output.Fail("Could not write " + hooksPath + ": " + err.Error())
	} else {
		output.Success("Wrote Grok hooks to " + hooksPath)
	}

	output.Info("Checking Grok rules...")
	own, err := nativeGrokRules().settle(rulesFor("grok", bp.DataDir))
	if err != nil {
		output.Fail("Could not update " + rule + ": " + err.Error())
	}

	output.Header("═══ Istaryo → Grok setup complete ═══")
	venvPythonVer, _ := runner.RunCapture(bp.VenvPython, "--version")
	if venvPythonVer != "" {
		output.Info("Python:     " + venvPythonVer + " (" + bp.VenvPython + ")")
	}
	output.Info("Data:       " + bp.DataDir)
	output.Info("MCP config: " + config)
	if own {
		output.Info("Rule:       " + rule)
	} else {
		output.Info("Rule:       " + nativeGrokRules().claude + " (Grok reads Claude Code's, so it gets no second copy)")
	}
	output.Info("Hooks:      " + hooksPath)
	output.Info("Next steps:")
	output.Info("  1. Start a new Grok session to pick up the MCP server, rules and hooks")
	output.Info("  2. Run 'grok mcp list' to confirm imprint is listed")
	output.Info("  3. Grok asks before it uses Istaryo's tools; 'grok -p' needs --allow 'MCPTool(imprint__*)' for them")
}

// grokInstalled: Grok's home exists once it has run; the command exists once
// it is installed.
func grokInstalled() bool {
	if platform.DirExists(platform.GrokHome()) {
		return true
	}
	_, err := exec.LookPath("grok")
	return err == nil
}

// grokServer is Istaryo's entry in Grok's mcp_servers table.
func grokServer(command string, args []any, env map[string]any) map[string]any {
	return map[string]any{"command": command, "args": args, "env": env}
}

// grokSessionEnv is the env Istaryo's Grok entries need, natively and in a
// WSL profile. Grok starts MCP servers without the session's own variables, so
// the workspace pin and the Dispatched run's marker are references it expands;
// it leaves a reference to an unset variable as written, which the server
// treats as unset (imprint/session_env.py). Grok introduces itself to servers
// as Cursor, so IMPRINT_CLIENT says whose session it is.
func grokSessionEnv() map[string]any {
	return map[string]any{
		"IMPRINT_CLIENT":       "grok",
		"IMPRINT_WORKSPACE":    "${IMPRINT_WORKSPACE}",
		"IMPRINT_DISPATCH_RUN": "${IMPRINT_DISPATCH_RUN}",
	}
}

// grokHooks are the hooks Istaryo registers with Grok. Grok also runs Claude
// Code's hooks, and runs a command it finds in both files once, so on every
// platform these are byte for byte the commands Claude Code gets. SessionStart
// has no matcher: Grok's sources are "new" and "load", not Claude Code's.
// Grok ignores async and reports it as an error, so no hook sets it, and it
// shows nothing a PreCompact hook says, so there is none.
func grokHooks(hp hooks.Paths) []hookSpec {
	specs := []hookSpec{
		{"SessionStart", "", hooks.SessionStartCommand(hp), 10, false},
		{"Stop", "", hooks.StopCommand(hp), 120, false},
		{"PostToolUse", "mcp__imprint__search", hooks.PostSearchSentinelCommand(hp), 10, false},
		{"PreToolUse", "Read|Grep|Glob", hooks.PreReadGateCommand(hp), 10, false},
	}
	if runtime.GOOS != "windows" { // the notice hooks need a shell
		specs = append(specs, grokNoticeHooks(func(event string) string { return hooks.ToolNoticesCommand(hp, event) })...)
	}
	return specs
}

// grokNoticeHooks are Grok's notice hooks, natively and in a WSL profile
// (ADR 0475): after every tool call, and before one of Istaryo's, which tells
// Istaryo's server the conversation. Grok drops what a prompt hook prints, so
// there is none.
func grokNoticeHooks(command func(event string) string) []hookSpec {
	return []hookSpec{
		{"PostToolUse", "", command("PostToolUse"), 5, false},
		{"PostToolUseFailure", "", command("PostToolUseFailure"), 5, false},
		{"PreToolUse", "mcp__imprint__.*", command("PreToolUse"), 5, false},
	}
}

// grokHooksFile renders the hooks file Istaryo owns in Grok's hooks folder.
func grokHooksFile(specs []hookSpec) []byte {
	events := map[string]any{}
	for _, spec := range specs {
		group := map[string]any{"hooks": []any{map[string]any{"type": "command", "command": spec.command, "timeout": spec.timeout}}}
		if spec.matcher != "" {
			group["matcher"] = spec.matcher
		}
		groups, _ := events[spec.event].([]any)
		events[spec.event] = append(groups, group)
	}
	var data bytes.Buffer
	encoder := json.NewEncoder(&data)
	encoder.SetEscapeHTML(false)
	encoder.SetIndent("", "  ")
	_ = encoder.Encode(map[string]any{"hooks": events})
	return data.Bytes()
}

// grokRules are the files that decide which rules reach a Grok session, in
// the user's home or a WSL profile as this runtime reads it.
type grokRules struct {
	rule   string // Istaryo's file in Grok's rules folder
	claude string // Claude Code's user instructions, which Grok loads too
	config string // Grok's config.toml
}

func nativeGrokRules() grokRules {
	return grokRules{platform.GrokRulePath(), filepath.Join(platform.HomeDir(), ".claude", "CLAUDE.md"), platform.GrokConfigPath()}
}

// claudeReaches reports whether Istaryo's block in Claude Code's CLAUDE.md
// reaches Grok: it is there and [compat.claude] agents is not off.
func (g grokRules) claudeReaches() bool {
	content, err := os.ReadFile(g.claude)
	if err != nil || !strings.Contains(string(content), instructions.MarkerStart) {
		return false
	}
	var doc struct {
		Compat struct {
			Claude struct {
				Agents *bool `toml:"agents"`
			} `toml:"claude"`
		} `toml:"compat"`
	}
	if raw, err := os.ReadFile(g.config); err == nil && toml.Unmarshal(raw, &doc) == nil && doc.Compat.Claude.Agents != nil {
		return *doc.Compat.Claude.Agents
	}
	return true
}

// settle writes text as Istaryo's block in Grok's rules file, or takes the
// block out when Claude Code's reaches Grok: Grok loads both and would show the
// model the same text twice. It reports whether Grok's own file carries it.
func (g grokRules) settle(text string) (bool, error) {
	if g.claudeReaches() {
		return false, g.remove()
	}
	_, err := mergeManagedRule(g.rule, text)
	return true, err
}

// remove takes Istaryo's block out of Grok's rules file, and the file with it
// when the person added nothing.
func (g grokRules) remove() error { return removeRuleFile(g.rule) }

// removeRuleFile takes Istaryo's managed block out of a rules file Istaryo
// created, and deletes the file when nothing else is in it.
func removeRuleFile(file string) error {
	content, err := os.ReadFile(file)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	text := string(content)
	if strings.Contains(text, instructions.MarkerStart) && strings.Index(text, instructions.MarkerEnd) < strings.Index(text, instructions.MarkerStart) {
		return errors.New("incomplete Istaryo markers in " + file)
	}
	rest := instructions.MergeManaged(text, "")
	if !strings.Contains(text, instructions.MarkerStart) {
		rest = text // MergeManaged would append to a file without the block
	}
	if strings.TrimSpace(rest) == "" {
		return os.Remove(file)
	}
	if rest == text {
		return nil
	}
	return configfile.Write(file, []byte(rest))
}

// settleNativeGrokRules brings Grok's rules file in line after Claude Code's
// was written or removed. It does nothing while this runtime is not
// registered with Grok.
func settleNativeGrokRules(project string) error {
	entry, err := registeredEntry(grokRegistrations()[0])
	if err != nil || entry == nil || !belongsToRuntime(entry, project) {
		return nil // an unreadable config.toml was reported by Grok's own setup or cleanup
	}
	_, err = nativeGrokRules().settle(rulesFor("grok", platform.DataDir(project)))
	return err
}
