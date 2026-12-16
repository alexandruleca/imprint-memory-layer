package cmd

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"

	"github.com/hunter/imprint/internal/configfile"
	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/tomlutil"
	"github.com/pelletier/go-toml/v2"
)

type clientCleanup struct {
	registry           string
	keys               []string
	toml               bool
	hooks, rules, rule string
	// short is the short form of an owned rule file (ADR 0214), also removed.
	short string
	// createdRules marks rules as a file Istaryo created for its managed
	// block (Grok's): it goes too when nothing else is in it.
	createdRules bool
	permission   bool
	// stale marks a layout the client no longer reads, such as an older
	// Claude Desktop config: disconnect still cleans it, but an entry there
	// does not make the client connected.
	stale bool
	// owned is a file Imprint writes whole, such as Copilot's hooks file.
	// Like rules and hooks, another runtime's entry in registry protects it.
	owned string
	// instruction is a path Imprint lists in registry's "instructions"
	// array (OpenCode's); disconnect removes it from the list.
	instruction string
}

// The registrations of each client in the clients table: the files its
// setup handler writes, which disable cleans up and `imprint clients` reads.

func claudeCodeRegistrations() []clientCleanup {
	home := platform.HomeDir()
	claudeDir := filepath.Join(home, ".claude")
	registrations := []clientCleanup{{registry: filepath.Join(home, ".claude.json"), keys: []string{"mcpServers"}, hooks: filepath.Join(claudeDir, "settings.json"), rules: filepath.Join(claudeDir, "CLAUDE.md"), permission: true}}
	if dir := os.Getenv("CLAUDE_CONFIG_DIR"); dir != "" {
		registrations = append(registrations, clientCleanup{registry: filepath.Join(dir, ".claude.json"), keys: []string{"mcpServers"}, hooks: filepath.Join(dir, "settings.json"), rules: filepath.Join(dir, "CLAUDE.md"), permission: true})
	}
	return registrations
}

func claudeDesktopRegistrations() []clientCleanup {
	var registrations []clientCleanup
	read := platform.ClaudeDesktopConfigPath()
	for _, file := range platform.ClaudeDesktopConfigPaths() {
		registrations = append(registrations, clientCleanup{registry: file, keys: []string{"mcpServers"}, stale: file != read})
	}
	return registrations
}

// chatGPTDesktopRegistrations: ChatGPT Desktop registers through the Codex
// profile it shares, so disconnecting it disconnects Codex too. It has none
// while it is not installed, so Codex's entry alone does not show it
// connected and disconnecting it leaves Codex alone. From WSL its setup
// registers nothing (SetupChatGPTDesktop).
func chatGPTDesktopRegistrations() []clientCleanup {
	if onWSL() || !chatGPTDesktopInstalled() {
		return nil
	}
	return codexRegistrations()
}

func cursorRegistrations() []clientCleanup {
	current := clientCleanup{registry: platform.CursorMCPPath(), keys: []string{"mcpServers"}, hooks: platform.CursorHooksPath(), rules: platform.CursorRulePath(), rule: instructions.CursorRule,
		short: instructions.Rule("cursor", false)}
	// Where setup wrote the rule before ADR 0446.
	former := current
	former.rules = platform.CursorFormerRulePath()
	return []clientCleanup{current, former}
}

func codexRegistrations() []clientCleanup {
	registrations := []clientCleanup{{registry: platform.CodexConfigPath(), keys: []string{"mcp_servers"}, toml: true, hooks: platform.CodexHooksPath(), rules: platform.CodexAgentsPath()}}
	home := platform.HomeDir()
	if platform.CodexHome() != filepath.Join(home, ".codex") {
		dir := filepath.Join(home, ".codex")
		registrations = append(registrations, clientCleanup{registry: filepath.Join(dir, "config.toml"), keys: []string{"mcp_servers"}, toml: true, hooks: filepath.Join(dir, "hooks.json"), rules: filepath.Join(dir, "AGENTS.md")})
	}
	return registrations
}

// copilotRegistrations: the Copilot home's MCP servers, instructions and
// Imprint's hooks file, plus what setup wrote before ADR 0057. That is VS
// Code's user mcp.json entry, and a prompts file without front matter, which
// Copilot never applied; it is removed only while it is the generated one.
func copilotRegistrations() []clientCleanup {
	home := platform.CopilotHome()
	registrations := []clientCleanup{{registry: filepath.Join(home, "mcp-config.json"), keys: []string{"mcpServers"},
		rules: filepath.Join(home, "copilot-instructions.md"), owned: filepath.Join(home, "hooks", "imprint.json")}}
	prompts := instructions.MarkerStart + "\n" + instructions.CopilotRule + instructions.MarkerEnd + "\n"
	for _, dir := range platform.VSCodeUserDirs() {
		registrations = append(registrations, clientCleanup{registry: filepath.Join(dir, "mcp.json"), keys: []string{"servers"},
			rules: filepath.Join(dir, "prompts", "imprint.instructions.md"), rule: prompts})
	}
	return registrations
}

// clineRegistrations: Cline's MCP settings and Imprint's global rule, plus
// what setup wrote before ADR 0056. That is a rule in ~/.clinerules, which
// Cline reads only as a workspace's rules, and an entry in the VS Code
// extension's storage, which Cline 4 imports once and no longer reads.
func clineRegistrations() []clientCleanup {
	registrations := []clientCleanup{
		{registry: platform.ClineMCPSettingsPath(), keys: []string{"mcpServers"}, rules: platform.ClineRulesPath(), rule: instructions.ClineRule},
		{rules: filepath.Join(platform.HomeDir(), ".clinerules", "imprint.md"), rule: instructions.ClineRule},
	}
	for _, dir := range platform.VSCodeUserDirs() {
		registrations = append(registrations, clientCleanup{registry: filepath.Join(dir, "globalStorage", "saoudrizwan.claude-dev", "settings", "cline_mcp_settings.json"), keys: []string{"mcpServers"}})
	}
	return registrations
}

// openCodeRegistrations: OpenCode's global config (its "mcp" entry and the
// listed instructions file), the instructions file and Imprint's plugin.
// Setup writes the entry at "mcp.imprint", the layout OpenCode 1 reads and
// OpenCode 2 still reads and converts. OpenCode 2's own layout,
// "mcp.servers.imprint", where `opencode mcp add` and its documentation put
// servers, is read and cleaned too (verified against both releases' source,
// 1.19.6 and 2.4.2, 2026-11-28).
func openCodeRegistrations() []clientCleanup {
	config := platform.OpenCodeConfigPath()
	return []clientCleanup{{registry: config, keys: []string{"mcp"},
		rules: platform.OpenCodeRulePath(), rule: instructions.OpenCodeRule, short: instructions.Rule("opencode", false),
		owned: platform.OpenCodePluginPath(), instruction: platform.OpenCodeRulePath()},
		{registry: config, keys: []string{"mcp", "servers"}}}
}

// grokRegistrations: Grok's config.toml entry, Istaryo's hooks file and its
// rules file (ADR 0446).
func grokRegistrations() []clientCleanup {
	in := func(dir string) clientCleanup {
		return clientCleanup{registry: filepath.Join(dir, "config.toml"), keys: []string{"mcp_servers"}, toml: true,
			owned: filepath.Join(dir, "hooks", "imprint.json"), rules: filepath.Join(dir, "rules", "imprint.md"), createdRules: true}
	}
	registrations := []clientCleanup{in(platform.GrokHome())}
	if dir := filepath.Join(platform.HomeDir(), ".grok"); dir != platform.GrokHome() {
		registrations = append(registrations, in(dir))
	}
	return registrations
}

func openClawRegistrations() []clientCleanup {
	return []clientCleanup{{registry: platform.OpenClawMCPPath(), keys: []string{"mcp", "servers"}}}
}

// registrationsOf joins the selected clients' registrations; clients that
// share a registry (ChatGPT Desktop and Codex) list it once.
func registrationsOf(selected []client) []clientCleanup {
	seen := map[[2]string]bool{}
	var registrations []clientCleanup
	for _, c := range selected {
		for _, r := range c.registrations() {
			if key := [2]string{r.registry, r.rules}; !seen[key] {
				seen[key] = true
				registrations = append(registrations, r)
			}
		}
	}
	return registrations
}

// registeredEntry returns the "imprint" server entry in c's registry, or nil
// when the registry or the entry does not exist.
func registeredEntry(c clientCleanup) (any, error) {
	content, err := os.ReadFile(c.registry)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var doc map[string]any
	if c.toml {
		err = toml.Unmarshal(content, &doc)
	} else {
		doc, err = jsonutil.ReadJSON(c.registry)
	}
	if err != nil {
		return nil, fmt.Errorf("%s: %w", c.registry, err)
	}
	node := doc
	for _, key := range c.keys {
		node, _ = node[key].(map[string]any)
	}
	return node["imprint"], nil
}

// isConnected reports whether this runtime is registered in any of the
// registries the client reads.
func isConnected(c client, project string) (bool, error) {
	var failures []error
	for _, r := range c.registrations() {
		if r.stale {
			continue
		}
		entry, err := registeredEntry(r)
		if err != nil {
			failures = append(failures, err)
		} else if entry != nil && belongsToRuntime(entry, project) {
			return true, nil
		}
	}
	return false, errors.Join(failures...)
}

// belongsToRuntime handles native stdio entries and WSL desktop wrappers.
// A same-named entry belonging to another installation is left untouched;
// one that names this runtime by its path before the rename is this
// runtime's (ADR 0434).
func belongsToRuntime(value any, project string) bool {
	if namesProject(value, project) {
		return true
	}
	former := formerProject(project)
	return former != "" && namesProject(value, former)
}

// namesProject reports whether an entry runs the runtime in project.
func namesProject(value any, project string) bool {
	switch v := value.(type) {
	case string:
		v = strings.TrimPrefix(v, "PYTHONPATH=")
		v = strings.ReplaceAll(v, `\`, "/")
		project = strings.ReplaceAll(project, `\`, "/")
		if runtime.GOOS == "windows" {
			v, project = strings.ToLower(v), strings.ToLower(project)
		}
		project = strings.TrimRight(project, `/\\`)
		return v == project || strings.Contains(v, project+"/") || strings.Contains(v, project+`\`)
	case map[string]any:
		for _, item := range v {
			if namesProject(item, project) {
				return true
			}
		}
	case []any:
		for _, item := range v {
			if namesProject(item, project) {
				return true
			}
		}
	}
	return false
}

// claudeNamesFormerProject reports whether Claude Code's registration runs
// this runtime from its path before the rename, which setup then replaces
// (ADR 0434).
func claudeNamesFormerProject(project string) bool {
	former := formerProject(project)
	if former == "" {
		return false
	}
	for _, r := range claudeCodeRegistrations() {
		if entry, err := registeredEntry(r); err == nil && entry != nil && namesProject(entry, former) && !namesProject(entry, project) {
			return true
		}
	}
	return false
}

// protectEntries puts -P into the entries an earlier release wrote, whose server
// loads modules from the folder the client starts it in (ADR 0450). Everything
// else in such an entry stays, and so does an entry the person wrote in another way.
func protectEntries(registrations []clientCleanup, project string) {
	for _, r := range registrations {
		value, err := registeredEntry(r)
		if err != nil {
			if content, _ := os.ReadFile(r.registry); strings.Contains(string(content), `"imprint"`) {
				output.Warn("Could not check the entry in " + err.Error() + ". If it starts Python with -m, put -P before that.")
			}
			continue
		}
		entry, _ := value.(map[string]any)
		args, _ := entry["args"].([]any)
		if !namesProject(entry["command"], platform.VenvDir(project)) || !slices.Equal(args, mcpServerArgs()[1:]) {
			continue
		}
		if _, err := jsonutil.EnsureMCPServerNested(r.registry, r.keys, "imprint", map[string]any{"args": mcpServerArgs()}); err != nil {
			output.Warn("Could not update " + r.registry + ": " + err.Error())
			continue
		}
		output.Success("The MCP server in " + r.registry + " loads no code from your projects' folders now")
	}
}

func cleanupClient(c clientCleanup, project string) error {
	if c.registry != "" {
		entry, err := registeredEntry(c)
		if err != nil {
			return err
		}
		if entry != nil {
			if !belongsToRuntime(entry, project) {
				output.Skip("Preserving another runtime's registration and rules in " + c.registry)
				return nil
			}
			if c.toml {
				_, err = tomlutil.RemoveMCPServer(c.registry, "imprint")
			} else {
				_, err = jsonutil.RemoveMCPServerNested(c.registry, c.keys, "imprint")
			}
			if err != nil {
				return err
			}
			output.Success("Removed Istaryo from " + c.registry)
		}
		if c.instruction != "" {
			if err := removeOpenCodeInstruction(c.registry, c.instruction); err != nil {
				return fmt.Errorf("%s: %w", c.registry, err)
			}
		}
	}
	if c.owned != "" {
		if err := os.Remove(c.owned); err == nil {
			output.Success("Removed " + c.owned)
		} else if !os.IsNotExist(err) {
			return err
		}
	}
	if c.hooks != "" {
		// Current hook_entry paths and historical Imprint commands. This client
		// is known not to have a foreign Imprint registration at this point.
		_, err := jsonutil.RemoveHooksMatching(c.hooks, []string{"imprint/hook_entry.py", `imprint\hook_entry.py`, promptNoticesMarker, " " + hooks.NoticeHookCommand + " ", "imprint.cli_", "Imprint MCP available", "Imprint MCP gate", "COMPACTION IMMINENT", "Imprint MCP: compaction", filepath.Join(platform.DataDir(project), ".sessions"), filepath.ToSlash(filepath.Join(platform.DataDir(project), ".sessions"))})
		if err != nil {
			return fmt.Errorf("%s: %w", c.hooks, err)
		}
		if c.permission {
			if err := removePermission(c.hooks, "mcp__imprint__*"); err != nil {
				return err
			}
		}
	}
	if c.createdRules {
		return removeRuleFile(c.rules)
	}
	if c.rules != "" {
		content, err := os.ReadFile(c.rules)
		if os.IsNotExist(err) {
			return nil
		}
		if err != nil {
			return err
		}
		if c.rule != "" {
			if string(content) == c.rule || (c.short != "" && string(content) == c.short) {
				if err := os.Remove(c.rules); err != nil {
					return err
				}
				removeRuleFolder(c.rules)
				return nil
			}
			output.Skip("Preserving edited rule " + c.rules)
		} else if strings.Contains(string(content), instructions.MarkerStart) {
			if strings.Index(string(content), instructions.MarkerEnd) < strings.Index(string(content), instructions.MarkerStart) {
				return fmt.Errorf("incomplete Istaryo markers in %s", c.rules)
			}
			return configfile.Write(c.rules, []byte(instructions.MergeManaged(string(content), "")))
		}
	}
	return nil
}

// removeRuleFolder removes the folder Istaryo made for its own rule (Cursor's,
// platform.CursorRulePath), unless something else is in it.
func removeRuleFolder(rule string) {
	if folder := filepath.Dir(rule); filepath.Base(folder) == "imprint" {
		_ = os.Remove(folder)
	}
}

func removePermission(file, permission string) error {
	doc, err := jsonutil.ReadJSON(file)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	perms, _ := doc["permissions"].(map[string]any)
	allow, _ := perms["allow"].([]any)
	kept := make([]any, 0, len(allow))
	changed := false
	for _, entry := range allow {
		if text, ok := entry.(string); ok && text == permission {
			changed = true
		} else {
			kept = append(kept, entry)
		}
	}
	if !changed {
		return nil
	}
	perms["allow"] = kept
	return jsonutil.WriteJSON(file, doc)
}

// disconnectClients removes this runtime from the selected clients: their
// local registrations and the WSL profiles recorded for them.
func disconnectClients(selected []client, project string) error {
	var failures []error
	names := make([]string, 0, len(selected))
	for _, c := range selected {
		names = append(names, c.name)
	}
	// Remove WSL first: unavailable distributions must keep a retryable runtime.
	if err := cleanupWSLRegistrations(project, names); err != nil {
		failures = append(failures, err)
	}
	if err := cleanupNativeClients(registrationsOf(selected), project); err != nil {
		failures = append(failures, err)
	}
	// Without Claude Code's block, a connected Grok needs its own (ADR 0446).
	if err := settleNativeGrokRules(project); err != nil {
		failures = append(failures, err)
	}
	// Skills and personas leave the folders no connected client reads now.
	applySkills(platform.VenvPython(project), project, platform.DataDir(project))
	return errors.Join(failures...)
}

func cleanupNativeClients(clients []clientCleanup, project string) error {
	// Every Cline registry shares Imprint's Cline rule files. A foreign entry
	// in any of them protects those rules even if the others are absent.
	clineRegistries := map[string]bool{}
	for _, c := range clineRegistrations() {
		if c.registry != "" {
			clineRegistries[c.registry] = true
		}
	}
	protectClineRule := false
	for _, c := range clients {
		if !clineRegistries[c.registry] {
			continue
		}
		doc, err := jsonutil.ReadJSON(c.registry)
		if err != nil && !os.IsNotExist(err) {
			protectClineRule = true
			continue
		}
		servers, _ := doc["mcpServers"].(map[string]any)
		if entry, exists := servers["imprint"]; exists && !belongsToRuntime(entry, project) {
			protectClineRule = true
		}
	}
	var failures []error
	for _, client := range clients {
		if protectClineRule && client.rule == instructions.ClineRule {
			client.rules = ""
		}
		if err := cleanupClient(client, project); err != nil {
			failures = append(failures, err)
		}
	}
	return errors.Join(failures...)
}
