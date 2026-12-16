package cmd

import (
	"encoding/json"
	"maps"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/platform"
	"github.com/pelletier/go-toml/v2"
)

func grokTestHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("GROK_HOME", "")
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	t.Setenv("IMPRINT_DATA_DIR", "")
	t.Setenv("IMPRINT_INSTRUCTIONS_FULL_RULES", "")
	t.Setenv("PATH", "")
	return home
}

func readTOML(t *testing.T, file string) map[string]any {
	t.Helper()
	content, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var doc map[string]any
	if err := toml.Unmarshal(content, &doc); err != nil {
		t.Fatalf("%v: %s", err, content)
	}
	return doc
}

func exists(file string) bool {
	_, err := os.Stat(file)
	return err == nil
}

const grokUserConfig = `# my settings
[ui]
theme = "mine"

[mcp_servers.other]
command = "keep-other"
`

// Grok gets an MCP entry, rules and a hooks file in its own home, beside what
// the person keeps there; connecting again changes nothing and disconnect
// takes out exactly what connect added (ADR 0446).
func TestSetupGrokConnectsReconnectsAndDisconnects(t *testing.T) {
	home := grokTestHome(t)
	project := filepath.Join(home, "runtime")
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	connect := func() {
		t.Helper()
		if !connectClients("grok", func() backendPaths { return bp }) {
			t.Fatal("grok is no client")
		}
	}

	connect() // not installed: nothing is written
	if entries, _ := os.ReadDir(home); len(entries) != 0 {
		t.Fatalf("connect without Grok wrote %v", entries)
	}

	grok := filepath.Join(home, ".grok")
	config := filepath.Join(grok, "config.toml")
	writeCleanupFixture(t, config, grokUserConfig)
	writeCleanupFixture(t, filepath.Join(grok, "rules", "mine.md"), "my rule\n")
	writeCleanupFixture(t, filepath.Join(grok, "hooks", "mine.json"), `{"hooks":{}}`)
	read := func() []string {
		t.Helper()
		var contents []string
		for _, file := range []string{config, platform.GrokRulePath(), platform.GrokHooksPath()} {
			content, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			contents = append(contents, string(content))
		}
		return contents
	}
	connect()
	first := read()
	connect()
	if again := read(); !slices.Equal(first, again) {
		t.Fatalf("connecting again changed the files:\n%q\n%q", first, again)
	}

	doc := readTOML(t, config)
	servers := doc["mcp_servers"].(map[string]any)
	entry, _ := servers["imprint"].(map[string]any)
	env, _ := entry["env"].(map[string]any)
	if entry["command"] != bp.VenvPython || !slices.Equal(entry["args"].([]any), mcpServerArgs()) || servers["other"] == nil ||
		doc["ui"].(map[string]any)["theme"] != "mine" || !strings.Contains(first[0], "# my settings") {
		t.Fatalf("config.toml = %s", first[0])
	}
	// Grok calls itself Cursor and hides its environment from the server (ADR 0446).
	for name, value := range map[string]string{"PYTHONPATH": project, "IMPRINT_DATA_DIR": bp.DataDir, "IMPRINT_CLIENT": "grok",
		"IMPRINT_WORKSPACE": "${IMPRINT_WORKSPACE}", "IMPRINT_DISPATCH_RUN": "${IMPRINT_DISPATCH_RUN}"} {
		if env[name] != value {
			t.Errorf("env %s = %v, want %s", name, env[name], value)
		}
	}
	if !strings.Contains(first[1], instructions.MarkerStart) || !strings.Contains(first[1], "Load the `imprint` skill") {
		t.Fatalf("rule = %s", first[1])
	}

	// A server the person commented out below Istaryo's table stays.
	const off = "\n# [mcp_servers.off]\n# command = \"mine\"\n"
	writeCleanupFixture(t, config, first[0]+off)
	connect()
	if again := readFile(t, config); again != first[0]+off {
		t.Fatalf("connecting again changed the comments below the table:\n%s", again)
	}
	selected, _ := selectClients("grok")
	if ok, err := isConnected(selected[0], project); err != nil || !ok {
		t.Fatalf("connected = %v, %v", ok, err)
	}

	if err := disconnectClients(selected, project); err != nil {
		t.Fatal(err)
	}
	if ok, _ := isConnected(selected[0], project); ok {
		t.Fatal("disconnect left Grok connected")
	}
	if servers := readTOML(t, config)["mcp_servers"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil {
		t.Fatalf("servers after disconnect: %v", servers)
	}
	if content := readFile(t, config); !strings.HasSuffix(content, off) {
		t.Fatalf("disconnect removed the comments below the table:\n%s", content)
	}
	if exists(platform.GrokRulePath()) || exists(platform.GrokHooksPath()) {
		t.Fatal("disconnect left Istaryo's files")
	}
	if !exists(filepath.Join(grok, "rules", "mine.md")) || !exists(filepath.Join(grok, "hooks", "mine.json")) {
		t.Fatal("disconnect removed the person's files")
	}
}

// What the person adds to Istaryo's rules file stays, through a reconnect and
// a disconnect; another installation's registration is left alone.
func TestGrokCleanupKeepsThePersonsTextAndAnotherRuntime(t *testing.T) {
	home := grokTestHome(t)
	project := filepath.Join(home, "runtime")
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	writeCleanupFixture(t, platform.GrokConfigPath(), "")
	connect := func() { connectClients("grok", func() backendPaths { return bp }) }
	connect()
	rule := platform.GrokRulePath()
	content, _ := os.ReadFile(rule)
	writeCleanupFixture(t, rule, string(content)+"\nAnswer in French.\n")
	connect()
	if content, _ := os.ReadFile(rule); !strings.Contains(string(content), "Answer in French.") || strings.Count(string(content), instructions.MarkerStart) != 1 {
		t.Fatalf("rule after reconnect: %s", content)
	}
	selected, _ := selectClients("grok")
	if err := disconnectClients(selected, filepath.Join(home, "another runtime")); err != nil {
		t.Fatal(err)
	}
	if ok, _ := isConnected(selected[0], project); !ok || !exists(platform.GrokHooksPath()) {
		t.Fatal("another installation's disconnect removed this one's registration")
	}
	if err := disconnectClients(selected, project); err != nil {
		t.Fatal(err)
	}
	if content, _ := os.ReadFile(rule); strings.TrimSpace(string(content)) != "Answer in French." {
		t.Fatalf("rule after disconnect: %q", content)
	}
}

// Grok also loads ~/.claude/CLAUDE.md and shows the model every copy of the
// same text, so its own rules file carries Istaryo's block only while Claude
// Code's does not reach it, whichever client is connected or disconnected
// last (ADR 0446).
func TestGrokGetsIstaryosRulesOnce(t *testing.T) {
	home := grokTestHome(t)
	project := filepath.Join(home, "runtime")
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	writeCleanupFixture(t, platform.GrokConfigPath(), grokUserConfig)
	if err := os.MkdirAll(filepath.Join(home, ".cursor"), 0o755); err != nil {
		t.Fatal(err)
	}
	connect := func(target string) { connectClients(target, func() backendPaths { return bp }) }
	claude := filepath.Join(home, ".claude", "CLAUDE.md")
	block := instructions.MarkerStart + "\n" + instructions.Rule("claude-code", false) + instructions.MarkerEnd + "\n"
	own := func(want bool, when string) {
		t.Helper()
		if exists(platform.GrokRulePath()) != want {
			t.Fatalf("%s: Grok's own rules file exists = %v", when, !want)
		}
	}

	connect("grok")
	own(true, "Claude Code not connected")
	writeCleanupFixture(t, claude, "My guidance.\n\n"+block)
	connect("cursor") // any later connect brings the files in line
	own(false, "Claude Code's block reaches Grok")
	if exists(platform.CursorFormerRulePath()) || !exists(platform.CursorRulePath()) {
		t.Fatal("Cursor's rule is where Grok would load it too")
	}
	connect("grok")
	own(false, "reconnected beside Claude Code")
	writeCleanupFixture(t, platform.GrokConfigPath(), grokUserConfig+"\n[compat.claude]\nagents = false\n")
	connect("grok")
	own(true, "the person switched Claude Code's instructions off in Grok")
	writeCleanupFixture(t, platform.GrokConfigPath(), strings.ReplaceAll(readFile(t, platform.GrokConfigPath()), "agents = false", "agents = true"))
	connect("grok")
	own(false, "switched on again")

	// Claude Code's block leaves with its registration.
	claudeCode, _ := selectClients("claude-code")
	writeCleanupFixture(t, filepath.Join(home, ".claude.json"), `{"mcpServers":{"imprint":{"command":`+jsonString(bp.VenvPython)+`}}}`)
	if err := disconnectClients(claudeCode, project); err != nil {
		t.Fatal(err)
	}
	if content := readFile(t, claude); strings.TrimSpace(content) != "My guidance." {
		t.Fatalf("CLAUDE.md = %q", content)
	}
	own(true, "Claude Code disconnected")
	// Disconnecting every client leaves none.
	if err := disconnectClients(clients, project); err != nil {
		t.Fatal(err)
	}
	own(false, "all disconnected")
}

func readFile(t *testing.T, file string) string {
	t.Helper()
	content, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	return string(content)
}

func jsonString(value string) string {
	data, _ := json.Marshal(value)
	return string(data)
}

// Grok runs a command that its own hooks and Claude Code's both name once, so
// each of its hooks is the very command Claude Code gets; its sessions start
// with sources Claude Code's matcher does not name (ADR 0446).
func TestGrokHooksAreClaudeCodesCommands(t *testing.T) {
	hp := hooks.Paths{ProjectDir: "/opt/o'brien", VenvPython: "/opt/o'brien/python", DataDir: "/data"}
	claude := map[string]string{} // command → matcher
	for _, spec := range claudeCodeHooks(hp, true) {
		claude[spec.event+" "+spec.command] = spec.matcher
	}
	specs := grokHooks(hp)
	notices := map[string]string{}
	for _, spec := range specs {
		if spec.event == "PreToolUse" && spec.command == hooks.ToolNoticesCommand(hp, "PreToolUse") {
			notices[spec.event] = spec.matcher // tells Istaryo's server the conversation; Claude Code's knows it
			continue
		}
		if spec.command == hooks.ToolNoticesCommand(hp, spec.event) {
			notices[spec.event] = spec.matcher
		}
		matcher, ok := claude[spec.event+" "+spec.command]
		if !ok {
			t.Errorf("Grok would run %s twice: Claude Code's command is not %s", spec.event, spec.command)
		}
		if spec.async || spec.timeout == 0 {
			t.Errorf("%s: async %v, timeout %d", spec.event, spec.async, spec.timeout)
		}
		if want := map[bool]string{true: "", false: matcher}[spec.event == "SessionStart"]; spec.matcher != want {
			t.Errorf("%s matcher = %q, want %q", spec.event, spec.matcher, want)
		}
	}
	want := map[string]string{"PostToolUse": "", "PostToolUseFailure": "", "PreToolUse": "mcp__imprint__.*"}
	if runtime.GOOS == "windows" {
		want = map[string]string{}
	}
	if !maps.Equal(notices, want) {
		t.Errorf("Grok's notice hooks = %v, want %v", notices, want)
	}
	var file struct {
		Hooks map[string][]struct {
			Matcher string
			Hooks   []struct {
				Type, Command string
				Timeout       int
			}
		}
	}
	if err := json.Unmarshal(grokHooksFile(specs), &file); err != nil {
		t.Fatal(err)
	}
	for _, spec := range specs {
		written := 0
		for _, group := range file.Hooks[spec.event] {
			if group.Matcher == spec.matcher && len(group.Hooks) == 1 && group.Hooks[0].Type == "command" &&
				group.Hooks[0].Command == spec.command && group.Hooks[0].Timeout == spec.timeout {
				written++
			}
		}
		if written != 1 {
			t.Errorf("%s %s in the hooks file: %+v", spec.event, spec.matcher, file.Hooks[spec.event])
		}
	}
}

// GROK_HOME moves every file Istaryo writes for Grok.
func TestGrokHomeIsHonoured(t *testing.T) {
	home := grokTestHome(t)
	elsewhere := filepath.Join(home, "grok elsewhere")
	t.Setenv("GROK_HOME", elsewhere)
	if err := os.MkdirAll(elsewhere, 0o755); err != nil {
		t.Fatal(err)
	}
	bp := backendPaths{ProjectDir: filepath.Join(home, "runtime"), VenvPython: filepath.Join(home, "runtime", "python"), DataDir: filepath.Join(home, "data")}
	connectClients("grok", func() backendPaths { return bp })
	for _, file := range []string{"config.toml", "hooks/imprint.json", "rules/imprint.md"} {
		if !exists(filepath.Join(elsewhere, filepath.FromSlash(file))) {
			t.Errorf("%s is not in GROK_HOME", file)
		}
	}
	if exists(filepath.Join(home, ".grok")) {
		t.Error("setup wrote to ~/.grok")
	}
}

// wslFixture is a WSL home on this computer's disk.
func wslFixture(t *testing.T) (root string, local func(string) string) {
	t.Helper()
	grokTestHome(t)
	root = t.TempDir()
	return root, func(value string) string {
		return filepath.Join(root, "profiles", filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
}

// Grok and OpenCode run inside WSL: registering one gives its Linux home the
// bridge launcher and the files the native registration writes, every command
// through the launcher, and removing it takes out only those (ADR 0446).
func TestWSLGrokRegistration(t *testing.T) {
	root, local := wslFixture(t)
	project := filepath.Join(root, "runtime")
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = answerWSL(local, nil)
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/o'brien", ClaudeHome: "/home/o'brien/.claude", GrokHome: "/home/o'brien/.grok"}
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	config := local(path.Join(p.GrokHome, "config.toml"))
	rule := local(path.Join(p.GrokHome, "rules", "imprint.md"))
	hooksFile := local(path.Join(p.GrokHome, "hooks", "imprint.json"))
	launcher := path.Join(p.GrokHome, "imprint-wsl")
	writeCleanupFixture(t, config, grokUserConfig)
	var executable []string
	apply := func(target string) {
		t.Helper()
		if err := saveWSLRegistration(project, wslRegistration{Profile: p, Target: target}, false); err != nil {
			t.Fatal(err)
		}
		if err := applyWSLProfile(p, bp, target, local, func(file string) error { executable = append(executable, file); return nil }); err != nil {
			t.Fatal(err)
		}
		if err := settleWSLGrokRules(project, p, local); err != nil {
			t.Fatal(err)
		}
	}
	apply("grok")
	first := []string{readFile(t, config), readFile(t, rule), readFile(t, hooksFile), readFile(t, local(launcher))}
	apply("grok")
	if again := []string{readFile(t, config), readFile(t, rule), readFile(t, hooksFile), readFile(t, local(launcher))}; !slices.Equal(first, again) {
		t.Fatalf("registering again changed the profile:\n%q\n%q", first, again)
	}
	prompt := path.Join(p.GrokHome, wslPromptName)
	if !slices.Equal(executable, []string{launcher, prompt, launcher, prompt}) {
		t.Fatalf("made executable: %v", executable)
	}
	servers := readTOML(t, config)["mcp_servers"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	env := entry["env"].(map[string]any)
	if entry["command"] != launcher || !slices.Equal(entry["args"].([]any), []any{"mcp"}) || env["IMPRINT_CLIENT"] != "grok" || servers["other"] == nil {
		t.Fatalf("config.toml = %s", first[0])
	}
	// Apostrophes in the home are quoted for the shell that runs the hooks.
	for _, action := range []string{"session-start", "stop", "post-search", "pre-read"} {
		if !strings.Contains(first[2], jsonEscape(shellQuote(launcher)+" hook "+action)) {
			t.Errorf("no %s hook: %s", action, first[2])
		}
	}
	// Around tool calls the notice hooks run the script beside the launcher (ADR 0475).
	for _, event := range []string{"PostToolUse", "PostToolUseFailure", "PreToolUse"} {
		if strings.Count(first[2], jsonEscape(shellQuote(prompt)+" "+event)+`"`) != 1 {
			t.Errorf("no %s notice hook: %s", event, first[2])
		}
	}

	// Claude Code registered in the same home brings its block, so Grok's own goes, and back.
	apply("claude-code")
	if exists(rule) {
		t.Fatal("Grok would load Istaryo's rules twice")
	}
	if err := removeWSLProfile(p, "claude-code", local); err != nil {
		t.Fatal(err)
	}
	if err := settleWSLGrokRules(project, p, local); err != nil {
		t.Fatal(err)
	}
	if readFile(t, rule) != first[1] {
		t.Fatal("Grok has no rules once Claude Code is removed")
	}

	if err := removeWSLProfile(p, "grok", local); err != nil {
		t.Fatal(err)
	}
	if err := settleWSLGrokRules(project, p, local); err != nil { // as imprint wsl remove does
		t.Fatal(err)
	}
	for _, gone := range []string{rule, hooksFile, local(launcher), local(prompt)} {
		if exists(gone) {
			t.Fatalf("%s remains", gone)
		}
	}
	if servers := readTOML(t, config)["mcp_servers"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil {
		t.Fatalf("removal left %v", servers)
	}
}

// jsonEscape is value as it appears inside a JSON string.
func jsonEscape(value string) string { return strings.Trim(jsonString(value), `"`) }

func TestWSLOpenCodeRegistration(t *testing.T) {
	root, local := wslFixture(t)
	project := filepath.Join(root, "runtime")
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/test", OpenCodeHome: "/home/test/.config/opencode", OpenCodeData: "/home/test/.local/share/opencode"}
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	config := local(path.Join(p.OpenCodeHome, "opencode.json"))
	rule := path.Join(p.OpenCodeHome, "imprint.md")
	plugin := local(path.Join(p.OpenCodeHome, "plugins", "imprint.js"))
	launcher := path.Join(p.OpenCodeHome, "imprint-wsl")
	writeCleanupFixture(t, config, `{"instructions":["mine.md"],"mcp":{"other":{"type":"remote","url":"https://example.com"}}}`)
	apply := func() {
		t.Helper()
		if err := applyWSLProfile(p, bp, "opencode", local, func(string) error { return nil }); err != nil {
			t.Fatal(err)
		}
	}
	apply()
	first := []string{readFile(t, config), readFile(t, plugin)}
	apply()
	if again := []string{readFile(t, config), readFile(t, plugin)}; !slices.Equal(first, again) {
		t.Fatalf("registering again changed the profile:\n%q\n%q", first, again)
	}
	data, err := jsonutil.ReadJSON(config)
	if err != nil {
		t.Fatal(err)
	}
	servers := data["mcp"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	if entry["type"] != "local" || !slices.Equal(entry["command"].([]any), []any{launcher, "mcp"}) || entry["enabled"] != true || servers["other"] == nil {
		t.Fatalf("opencode.json = %s", first[0])
	}
	// OpenCode reads the rule by its Linux path.
	if list := data["instructions"].([]any); !slices.Equal(list, []any{"mine.md", rule}) || readFile(t, local(rule)) != instructions.Rule("opencode", false) {
		t.Fatalf("instructions = %v", list)
	}
	if !strings.Contains(first[1], `const COMMAND = "`+launcher+`"`) || !strings.Contains(first[1], `const ARGS = ["hook","opencode-idle"]`) ||
		!strings.Contains(first[1], "const DATA = "+jsonString(bp.DataDir)+"\n") {
		t.Fatalf("plugin = %s", first[1])
	}

	// Another runtime's entry is not this launcher's to remove.
	writeCleanupFixture(t, config, strings.Replace(first[0], launcher, "/other/runtime", 1))
	if err := removeWSLProfile(p, "opencode", local); err == nil {
		t.Fatal("removed another runtime's entry")
	}
	writeCleanupFixture(t, config, first[0])
	if err := removeWSLProfile(p, "opencode", local); err != nil {
		t.Fatal(err)
	}
	data, _ = jsonutil.ReadJSON(config)
	if servers := data["mcp"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil || !slices.Equal(data["instructions"].([]any), []any{"mine.md"}) {
		t.Fatalf("removal left %v", data)
	}
	for _, gone := range []string{local(rule), plugin, local(launcher)} {
		if exists(gone) {
			t.Fatalf("%s remains", gone)
		}
	}
}

// Disable and disconnect go through the recorded registrations, where Grok's
// rules follow Claude Code's too.
func TestDisconnectingClaudeCodeInWSLGivesGrokItsRules(t *testing.T) {
	root, local := wslFixture(t)
	project := filepath.Join(root, "runtime")
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = answerWSL(local, nil)
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/test", ClaudeHome: "/home/test/.claude", GrokHome: "/home/test/.grok"}
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	for _, target := range []string{"claude-code", "grok"} {
		if err := saveWSLRegistration(project, wslRegistration{Profile: p, Target: target}, false); err != nil {
			t.Fatal(err)
		}
		if err := applyWSLProfile(p, bp, target, local, func(string) error { return nil }); err != nil {
			t.Fatal(err)
		}
	}
	rule := local("/home/test/.grok/rules/imprint.md")
	if exists(rule) {
		t.Fatal("Grok's own rules beside Claude Code's")
	}
	if err := cleanupWSLRegistrations(project, []string{"claude-code"}); err != nil {
		t.Fatal(err)
	}
	if !exists(rule) {
		t.Fatal("Grok lost Istaryo's rules with Claude Code")
	}
	if err := cleanupWSLRegistrations(project, []string{"grok"}); err != nil {
		t.Fatal(err)
	}
	if exists(rule) || exists(local("/home/test/.grok/imprint-wsl")) {
		t.Fatal("Grok's registration remains")
	}
}

// The probe finds Grok by its home and OpenCode by its configuration, its
// data or its installer's command, in the places each is told to use.
func TestWSLProbeFindsGrokAndOpenCode(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil || runtime.GOOS != "linux" {
		t.Skip("the probe runs in a distribution's Linux shell")
	}
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	env := []string{"PATH=/usr/bin:/bin"}
	runWSL = func(args ...string) (string, error) {
		at := slices.Index(args, "--exec")
		child := exec.Command(args[at+1], args[at+2:]...)
		child.Env = env
		out, err := child.Output()
		return string(out), err
	}
	home := t.TempDir()
	probe := func() [3]string {
		t.Helper()
		p, err := probeWSL("Ubuntu", "", home, "", "")
		if err != nil {
			t.Fatal(err)
		}
		return [3]string{p.GrokHome, p.OpenCodeHome, p.OpenCodeData}
	}
	if got := probe(); got != [3]string{} {
		t.Fatalf("an empty home: %v", got)
	}
	config, data := filepath.Join(home, ".config", "opencode"), filepath.Join(home, ".local", "share", "opencode")
	writeCleanupFixture(t, filepath.Join(home, ".opencode", "bin", "opencode"), "#!/bin/sh\n")
	if err := os.Chmod(filepath.Join(home, ".opencode", "bin", "opencode"), 0o700); err != nil {
		t.Fatal(err)
	}
	writeCleanupFixture(t, filepath.Join(home, ".grok", "config.toml"), "")
	if got := probe(); got != [3]string{filepath.Join(home, ".grok"), config, data} {
		t.Fatalf("installed: %v", got)
	}
	elsewhere := filepath.Join(home, "grok elsewhere")
	if err := os.MkdirAll(elsewhere, 0o700); err != nil {
		t.Fatal(err)
	}
	env = append(env, "GROK_HOME="+elsewhere, "OPENCODE_CONFIG_DIR="+home+"/oc", "XDG_DATA_HOME="+home+"/data")
	if got := probe(); got != [3]string{elsewhere, home + "/oc", home + "/data/opencode"} {
		t.Fatalf("moved by the environment: %v", got)
	}
}
