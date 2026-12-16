package cmd

import (
	"fmt"
	"path"
	"path/filepath"
	"runtime"
	"slices"
	"strings"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
)

// client is one AI tool Imprint connects to. The clients table is the one
// list of them: setup, enable, connect, disable, disconnect and imprint wsl
// resolve their target through it, their usage text names its entries, and
// `imprint clients` reports it, which is where the dashboard gets its choices.
type client struct {
	name    string
	label   string
	aliases []string
	// connect registers backend's runtime with the client. It returns
	// without changing anything when the client is not installed.
	connect func(backend func() backendPaths)
	// registrations are the files connect writes; disconnect cleans them up.
	registrations func() []clientCleanup
	// wslHome is the client's directory in a WSL profile, for the clients a
	// WSL profile can be registered for (imprint wsl setup). Claude Code,
	// Codex, Copilot and Cline run inside WSL (under Remote-WSL, Cline's
	// extension and Copilot's agent host run in the remote host) and get the
	// bridge launcher, MCP entry, rules and, where the client has them, hooks.
	// Cursor CLI runs inside WSL too: with it on the distribution's login
	// PATH, Cursor's profile gets the launcher, MCP entry and rule, no hooks
	// (ADR 0235). Without it, registering Cursor writes nothing and lets learn
	// read the conversations the Cursor app records there (ADR 0052). Grok and
	// OpenCode run inside WSL as well; Grok's conversations are not learned, so
	// it has no store (ADR 0446). Every registration puts the imprint command in
	// the home (ADR 0091).
	wslHome func(wslProfile) string
	// store is the directory where imprint learn reads the client's
	// conversations on this computer (imprint.cli_conversations --store
	// <name> <dir>), and wslStore that directory in a WSL profile registered
	// for the client. Both are nil for clients whose conversations are not
	// learned.
	store    func() string
	wslStore func(wslProfile) string
	// skills are the folders the client reads user-level skills from on this
	// computer, preferred first, and personas the folders it reads personas
	// (subagents) from, preferred first; nil for a client that reads neither.
	// The registry writes into the fewest of them that reach every connected
	// client (imprint.registry_files, ADRs 0169, 0171). personaFormat is how
	// the client's persona folders hold one: "" for Markdown with YAML front
	// matter (<name>.md), "codex" for Codex's TOML agent files (<name>.toml).
	skills        func() []string
	personas      func() []string
	personaFormat string
	// requireSkills are skill folders always written when the client is
	// connected, beside the fewest-folders plan (Cursor's own; ADR 0300).
	requireSkills func() []string
	// wslSkills and wslPersonas are the same folders in a WSL profile
	// registered for the client, as Linux paths in that profile's homes: the
	// registry writes into them too while the distribution runs (ADR 0301).
	wslSkills        func(wslProfile) []string
	wslPersonas      func(wslProfile) []string
	wslRequireSkills func(wslProfile) []string
}

// wslUnder is a folder under one of a WSL profile's homes; none when the
// probe found no such home.
func wslUnder(home string, parts ...string) []string {
	if home == "" {
		return nil
	}
	return []string{path.Join(append([]string{home}, parts...)...)}
}

var clients = []client{
	{name: "claude-code", label: "Claude Code", aliases: []string{"claude"}, connect: SetupClaudeCode, registrations: claudeCodeRegistrations,
		wslHome: func(p wslProfile) string { return p.ClaudeHome },
		store:   platform.ClaudeConfigDir, wslStore: func(p wslProfile) string { return p.ClaudeHome },
		skills:      func() []string { return []string{platform.ClaudeSkillsDir()} },
		personas:    func() []string { return []string{platform.ClaudeAgentsDir()} },
		wslSkills:   func(p wslProfile) []string { return wslUnder(p.ClaudeHome, "skills") },
		wslPersonas: func(p wslProfile) []string { return wslUnder(p.ClaudeHome, "agents") }},
	{name: "claude-desktop", label: "Claude Desktop", connect: SetupClaudeDesktop, registrations: claudeDesktopRegistrations},
	{name: "chatgpt-desktop", label: "ChatGPT Desktop", aliases: []string{"chatgpt"}, connect: SetupChatGPTDesktop, registrations: chatGPTDesktopRegistrations},
	{name: "cursor", label: "Cursor", connect: SetupCursor, registrations: cursorRegistrations,
		wslHome: func(p wslProfile) string { return p.CursorHome },
		store:   platform.CursorConfigDir, wslStore: func(p wslProfile) string { return p.CursorHome },
		skills: platform.CursorSkillsDirs, personas: platform.CursorAgentsDirs,
		requireSkills: func() []string { return []string{filepath.Join(platform.CursorConfigDir(), "skills")} },
		wslSkills: func(p wslProfile) []string {
			return append(append(append(wslUnder(p.Home, ".agents", "skills"), wslUnder(p.CursorHome, "skills")...),
				wslUnder(p.Home, ".claude", "skills")...), wslUnder(p.Home, ".codex", "skills")...)
		},
		wslRequireSkills: func(p wslProfile) []string { return wslUnder(p.CursorHome, "skills") },
		wslPersonas: func(p wslProfile) []string {
			return append(wslUnder(p.CursorHome, "agents"), wslUnder(p.Home, ".claude", "agents")...)
		}},
	{name: "codex", label: "Codex", connect: SetupCodex, registrations: codexRegistrations,
		wslHome: func(p wslProfile) string { return p.CodexHome },
		store:   platform.CodexHome, wslStore: func(p wslProfile) string { return p.CodexHome },
		skills:   func() []string { return []string{platform.AgentsSkillsDir()} },
		personas: func() []string { return []string{platform.CodexAgentsDir()} }, personaFormat: "codex",
		wslSkills:   func(p wslProfile) []string { return wslUnder(p.Home, ".agents", "skills") },
		wslPersonas: func(p wslProfile) []string { return wslUnder(p.CodexHome, "agents") }},
	{name: "copilot", label: "GitHub Copilot", connect: SetupCopilot, registrations: copilotRegistrations,
		wslHome: func(p wslProfile) string { return p.CopilotHome },
		store:   platform.CopilotHome, wslStore: func(p wslProfile) string { return p.CopilotHome },
		skills: platform.CopilotSkillsDirs,
		wslSkills: func(p wslProfile) []string {
			return append(wslUnder(p.Home, ".agents", "skills"), wslUnder(p.CopilotHome, "skills")...)
		}},
	// Cline keeps sessions in its data directory. Its environment overrides
	// count on this computer; a WSL profile's are not read (ADR 0026), so
	// there they are in the default place under the probed Cline directory.
	{name: "cline", label: "Cline", connect: SetupCline, registrations: clineRegistrations,
		wslHome: func(p wslProfile) string { return p.ClineHome },
		store:   platform.ClineSessionsDir, wslStore: wslClineSessions},
	// OpenCode keeps every session in a SQLite database in its data
	// directory; learn exports each one to a transcript (ADR 0124).
	{name: "opencode", label: "OpenCode", connect: SetupOpenCode, registrations: openCodeRegistrations,
		wslHome: func(p wslProfile) string { return p.OpenCodeHome },
		store:   platform.OpenCodeDataDir, wslStore: func(p wslProfile) string { return p.OpenCodeData },
		skills: platform.OpenCodeSkillsDirs,
		wslSkills: func(p wslProfile) []string {
			return append(append(wslUnder(p.Home, ".agents", "skills"), wslUnder(p.OpenCodeHome, "skills")...),
				wslUnder(p.Home, ".claude", "skills")...)
		}},
	// Grok reads Claude Code's and Cursor's files beside its own; SetupGrok
	// says how Istaryo acts once there (ADR 0446).
	{name: "grok", label: "Grok", connect: SetupGrok, registrations: grokRegistrations,
		wslHome: func(p wslProfile) string { return p.GrokHome },
		skills:  platform.GrokSkillsDirs,
		wslSkills: func(p wslProfile) []string {
			return append(wslUnder(p.Home, ".agents", "skills"), wslUnder(p.GrokHome, "skills")...)
		}},
	{name: "openclaw", label: "OpenClaw", aliases: []string{"clawdbot", "moltbot"}, connect: SetupOpenClaw, registrations: openClawRegistrations},
}

// selectClients resolves a target: one client by name or alias, or every
// client for "all". ok is false for an unknown target.
func selectClients(target string) (selected []client, ok bool) {
	if target == "all" {
		return clients, true
	}
	for _, c := range clients {
		if c.name == target || slices.Contains(c.aliases, target) {
			return []client{c}, true
		}
	}
	return nil, false
}

// ClientTargets is the usage text of a client target argument.
func ClientTargets() string {
	names := make([]string, 0, len(clients)+1)
	for _, c := range clients {
		names = append(names, c.name)
	}
	return strings.Join(append(names, "all"), " | ")
}

// wslTargets are the clients a WSL profile can be registered for.
func wslTargets() []string {
	var names []string
	for _, c := range clients {
		if c.wslHome != nil {
			names = append(names, c.name)
		}
	}
	return names
}

// WSLTargets is the usage text of a WSL target argument.
func WSLTargets() string {
	return strings.Join(wslTargets(), "|")
}

// wslTargetChoices names wslTargets for messages: "a, b or c".
func wslTargetChoices() string {
	names := wslTargets()
	return strings.Join(names[:len(names)-1], ", ") + " or " + names[len(names)-1]
}

// wslClientDir is a registered target's profile directory.
func wslClientDir(p wslProfile, target string) (string, error) {
	for _, c := range clients {
		if c.name == target && c.wslHome != nil {
			return c.wslHome(p), nil
		}
	}
	return "", fmt.Errorf("target must be %s", wslTargetChoices())
}

// wslNotLearned reports whether target can be registered for WSL but keeps
// conversations learn does not read.
func wslNotLearned(target string) bool {
	return slices.ContainsFunc(clients, func(c client) bool {
		return c.name == target && c.wslHome != nil && c.wslStore == nil
	})
}

// wslStoreDir is where learn reads a registered target's conversations.
func wslStoreDir(p wslProfile, target string) (string, error) {
	for _, c := range clients {
		if c.name == target && c.wslHome != nil && c.wslStore != nil {
			return c.wslStore(p), nil
		}
	}
	return "", fmt.Errorf("target must be %s", wslTargetChoices())
}

// setupHostsRan counts the clients whose handler found them installed and
// went on to connect them, so "all" can report that it found none.
var setupHostsRan int

// connectClients registers the runtime backend returns with the target's
// clients. Each handler skips its client when it is not installed. It
// returns false for an unknown target.
func connectClients(target string, backend func() backendPaths) bool {
	selected, ok := selectClients(target)
	if !ok {
		return false
	}
	// Skills and personas reach the clients once one of them used the
	// runtime (ADR 0169); a run that connected nothing writes nothing.
	var resolved *backendPaths
	used := func() backendPaths {
		if resolved == nil {
			bp := backend()
			resolved = &bp
		}
		return *resolved
	}
	defer func() {
		if resolved != nil {
			if err := settleNativeGrokRules(resolved.ProjectDir); err != nil {
				output.Warn("Could not update Grok's rules: " + err.Error())
			}
			applySkills(resolved.VenvPython, resolved.ProjectDir, resolved.DataDir)
		}
	}()
	if target != "all" {
		selected[0].connect(used)
		return true
	}
	setupHostsRan = 0
	for _, c := range selected {
		output.Header("─── " + c.name + " ───")
		c.connect(used)
	}
	if setupHostsRan == 0 {
		output.Warn("No supported clients found — install Claude Code, Claude Desktop, Cursor, Codex, Copilot, Cline, OpenCode, Grok, or OpenClaw, then run this again.")
	}
	return true
}

// Setup provisions the runtime (venv and dependencies) and connects the
// target's clients to it. It returns false for an unknown target.
func Setup(target string) bool {
	if !connectClients(target, setupBackend) {
		return false
	}
	// Every update and repair runs setup for all clients, which gives the
	// WSL homes this runtime registered the istaryo command too (ADR 0433);
	// setup for one client leaves WSL homes alone.
	if runtime.GOOS == "windows" && target == "all" {
		addWSLAliasCommands(platform.FindProjectDir())
	}
	// Every client now names Istaryo.app, so the link to it that an update
	// from a release before the rename left can go (ADR 0434).
	if target == "all" {
		retirePackageAppLink()
	}
	return true
}
