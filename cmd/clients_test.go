package cmd

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/tomlutil"
)

func TestClientTargetsResolveNamesAliasesAndAll(t *testing.T) {
	all, ok := selectClients("all")
	if !ok || len(all) != len(clients) {
		t.Fatalf("all selected %d of %d clients", len(all), len(clients))
	}
	for target, name := range map[string]string{"claude-code": "claude-code", "claude": "claude-code", "chatgpt": "chatgpt-desktop", "moltbot": "openclaw", "cursor": "cursor"} {
		got, ok := selectClients(target)
		if !ok || len(got) != 1 || got[0].name != name {
			t.Fatalf("%s resolved to %v", target, got)
		}
	}
	if _, ok := selectClients("vim"); ok {
		t.Fatal("unknown target accepted")
	}
	usage := ClientTargets()
	for _, c := range clients {
		if !strings.Contains(usage, c.name+" | ") {
			t.Fatalf("usage %q misses %s", usage, c.name)
		}
	}
	if !strings.HasSuffix(usage, " | all") {
		t.Fatalf("usage %q misses all", usage)
	}
}

func TestWSLTargetsAreTheClientsWithAWSLHome(t *testing.T) {
	if got := wslTargets(); !slices.Equal(got, []string{"claude-code", "cursor", "codex", "copilot", "cline", "opencode", "grok"}) {
		t.Fatalf("wsl targets %v", got)
	}
	if got := wslTargetChoices(); got != "claude-code, cursor, codex, copilot, cline, opencode or grok" {
		t.Fatalf("choices %q", got)
	}
	p := wslProfile{ClaudeHome: "/h/.claude", CodexHome: "/h/.codex", CursorHome: "/h/.cursor", ClineHome: "/h/.cline", CopilotHome: "/h/.copilot",
		GrokHome: "/h/.grok", OpenCodeHome: "/h/.config/opencode", OpenCodeData: "/h/.local/share/opencode"}
	for target, want := range map[string]string{"claude-code": p.ClaudeHome, "codex": p.CodexHome, "cursor": p.CursorHome, "cline": p.ClineHome, "copilot": p.CopilotHome,
		"opencode": p.OpenCodeHome, "grok": p.GrokHome} {
		if dir, err := wslClientDir(p, target); err != nil || dir != want {
			t.Fatalf("%s: %q, %v", target, dir, err)
		}
	}
	// Learn reads each target's store; Cline's sessions are in its data
	// directory, OpenCode's database in its own, and Grok's are not learned.
	for target, want := range map[string]string{"claude-code": p.ClaudeHome, "codex": p.CodexHome, "cursor": p.CursorHome, "cline": "/h/.cline/data/sessions", "copilot": p.CopilotHome, "opencode": p.OpenCodeData} {
		if dir, err := wslStoreDir(p, target); err != nil || dir != want || wslNotLearned(target) {
			t.Fatalf("%s store: %q, %v", target, dir, err)
		}
	}
	if !wslNotLearned("grok") {
		t.Fatal("learn expects a store for Grok")
	}
	if dir, err := wslStoreDir(wslProfile{Home: "/h"}, "cline"); err != nil || dir != "" {
		t.Fatalf("a profile without Cline has a Cline store: %q, %v", dir, err)
	}
	if _, err := wslClientDir(p, "vim"); err == nil || !strings.Contains(err.Error(), "claude-code, cursor, codex, copilot, cline, opencode or grok") {
		t.Fatalf("vim accepted: %v", err)
	}
}

func TestConnectClientsRunsOnlyTheTargetsHandlersWithTheGivenRuntime(t *testing.T) {
	saved := clients
	t.Cleanup(func() { clients = saved })
	runtime := backendPaths{ProjectDir: "/runtime", VenvPython: "/runtime/python", DataDir: "/runtime/data"}
	var connected []string
	fake := func(name string) client {
		return client{name: name, label: name, connect: func(backend func() backendPaths) {
			setupHostsRan++
			if backend() != runtime {
				t.Fatalf("%s connected another runtime", name)
			}
			connected = append(connected, name)
		}}
	}
	clients = []client{fake("a"), fake("b")}
	backend := func() backendPaths { return runtime }
	if !connectClients("b", backend) || !slices.Equal(connected, []string{"b"}) {
		t.Fatalf("one target connected %v", connected)
	}
	connected = nil
	if !connectClients("all", backend) || !slices.Equal(connected, []string{"a", "b"}) {
		t.Fatalf("all connected %v", connected)
	}
	if connectClients("c", backend) {
		t.Fatal("unknown target accepted")
	}
}

func TestClientsSharingARegistryListItOnce(t *testing.T) {
	shared := clientCleanup{registry: "/profile/.codex/config.toml"}
	own := clientCleanup{registry: "/profile/.cursor/mcp.json"}
	selected := []client{
		{name: "a", registrations: func() []clientCleanup { return []clientCleanup{shared} }},
		{name: "b", registrations: func() []clientCleanup { return []clientCleanup{shared, own} }},
	}
	got := registrationsOf(selected)
	if len(got) != 2 || got[0].registry != shared.registry || got[1].registry != own.registry {
		t.Fatalf("registrations %v", got)
	}
}

// Connect registers one client with the given runtime and disconnect
// removes only that client's registrations, in a disposable profile.
func TestConnectAndDisconnectOneClientLeaveTheOthersAlone(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("CODEX_HOME", "")
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	project := filepath.Join(home, "runtime")
	runtime := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, ".venv", "bin", "python"), DataDir: filepath.Join(project, "data")}
	if err := os.MkdirAll(filepath.Join(home, ".cursor"), 0o755); err != nil {
		t.Fatal(err)
	}
	codexConfig := filepath.Join(home, ".codex", "config.toml")
	writeCleanupFixture(t, codexConfig, "model = 'keep-model'\n")
	if _, err := tomlutil.EnsureMCPServer(codexConfig, "imprint", map[string]any{"command": runtime.VenvPython, "env": map[string]any{"PYTHONPATH": project}}); err != nil {
		t.Fatal(err)
	}
	cursor, _ := selectClients("cursor")
	codex, _ := selectClients("codex")
	connected := func(c []client) bool {
		t.Helper()
		ok, err := isConnected(c[0], project)
		if err != nil {
			t.Fatal(err)
		}
		return ok
	}
	if connected(cursor) || !connected(codex) {
		t.Fatal("fixture state wrong")
	}

	// The rule's place before ADR 0446: Grok reads it there, Cursor in both.
	rules := filepath.Join(home, ".cursor", "rules")
	former := filepath.Join(rules, "imprint.mdc")
	writeCleanupFixture(t, former, "an earlier release's rule")
	writeCleanupFixture(t, filepath.Join(rules, "mine.mdc"), "mine")
	if !connectClients("cursor", func() backendPaths { return runtime }) {
		t.Fatal("cursor target refused")
	}
	if !connected(cursor) || !connected(codex) {
		t.Fatal("connecting cursor did not connect only cursor")
	}
	rule := filepath.Join(rules, "imprint", "imprint.mdc")
	if _, err := os.Stat(rule); err != nil {
		t.Fatal("cursor rule not written")
	}
	if _, err := os.Stat(former); !os.IsNotExist(err) {
		t.Fatal("the rule's former copy remains")
	}

	if err := disconnectClients(cursor, project); err != nil {
		t.Fatal(err)
	}
	if connected(cursor) || !connected(codex) {
		t.Fatal("disconnecting cursor did not disconnect only cursor")
	}
	// The former copy was not this release's text, so it stays as a backup.
	left, _ := os.ReadDir(rules)
	if len(left) != 2 || !strings.HasPrefix(left[0].Name(), "imprint.mdc.imprint-") || !strings.HasSuffix(left[0].Name(), ".bak") || left[1].Name() != "mine.mdc" {
		t.Fatalf("cursor rules after disconnect: %v", left)
	}
	if kept := readFile(t, filepath.Join(rules, left[0].Name())); kept != "an earlier release's rule" {
		t.Fatalf("the backup holds %q", kept)
	}
	hooks, _ := os.ReadFile(filepath.Join(home, ".cursor", "hooks.json"))
	if strings.Contains(string(hooks), "hook_entry") {
		t.Fatalf("cursor hooks remain: %s", hooks)
	}

	if err := disconnectClients(codex, project); err != nil {
		t.Fatal(err)
	}
	if connected(codex) {
		t.Fatal("disconnecting codex left it connected")
	}
	content, _ := os.ReadFile(codexConfig)
	if !strings.Contains(string(content), "keep-model") {
		t.Fatalf("unrelated codex settings lost: %s", content)
	}
}

// Disconnecting one client removes only its WSL bridges, and repair keeps
// re-registering the other clients' installer selections.
func TestDisconnectingOneClientKeepsOtherWSLSelections(t *testing.T) {
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	writeCleanupFixture(t, filepath.Join(project, ".wsl-integrations.txt"), "Ubuntu|codex\nUbuntu|claude-code\nUbuntu|cursor\n")
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		if strings.Contains(strings.Join(args, " "), "imprint-probe") {
			return "/home/me\n/home/me/.claude\n/home/me/.codex\n/home/me/.claude.json\n/home/me/.cursor\n\n\n", nil
		}
		return answerWSL(func(value string) string {
			return filepath.Join(root, "profiles", filepath.FromSlash(strings.TrimPrefix(value, "/")))
		}, nil)(args...)
	}
	if err := cleanupWSLRegistrations(project, []string{"claude-code"}); err != nil {
		t.Fatal(err)
	}
	selections, _ := os.ReadFile(filepath.Join(project, ".wsl-integrations.txt"))
	if string(selections) != "Ubuntu|codex\nUbuntu|cursor\n" {
		t.Fatalf("selections after disconnecting claude-code: %q", selections)
	}
	if err := cleanupWSLRegistrations(project, wslTargets()); err != nil {
		t.Fatal(err)
	}
	selections, _ = os.ReadFile(filepath.Join(project, ".wsl-integrations.txt"))
	if len(selections) != 0 {
		t.Fatalf("selections after disconnecting every client: %q", selections)
	}
}

// A registration in a layout the client no longer reads (an older Claude
// Desktop config) is cleaned on disconnect but does not count as connected.
func TestStaleRegistrationIsNotConnectedButIsCleaned(t *testing.T) {
	home := t.TempDir()
	project := filepath.Join(home, "runtime")
	stale := filepath.Join(home, "old", "claude_desktop_config.json")
	doc, _ := json.Marshal(map[string]any{"mcpServers": map[string]any{"imprint": map[string]any{
		"command": "python", "env": map[string]any{"PYTHONPATH": project}}}})
	writeCleanupFixture(t, stale, string(doc))
	c := client{name: "desktop", label: "Desktop", registrations: func() []clientCleanup {
		return []clientCleanup{{registry: stale, keys: []string{"mcpServers"}, stale: true}}
	}}
	if ok, err := isConnected(c, project); err != nil || ok {
		t.Fatalf("stale registration counted as connected: %v %v", ok, err)
	}
	if err := disconnectClients([]client{c}, project); err != nil {
		t.Fatal(err)
	}
	entry, err := registeredEntry(clientCleanup{registry: stale, keys: []string{"mcpServers"}})
	if err != nil || entry != nil {
		t.Fatalf("stale registration not cleaned: %v %v", entry, err)
	}
}

// The clients table says where each client reads skills and personas
// (ADRs 0169, 0171): Claude Code and Cursor their own folders (ADR 0300), the
// others ~/.agents/skills first.
func TestClientsListTheFoldersTheyReadSkillsFrom(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	t.Setenv("COPILOT_HOME", "")
	t.Setenv("GROK_HOME", "")
	shared := filepath.Join(home, ".agents", "skills")
	cursorOwn := filepath.Join(home, ".cursor", "skills")
	want := map[string]string{"claude-code": filepath.Join(home, ".claude", "skills"), "codex": shared,
		"cursor": shared, "copilot": shared, "opencode": shared, "grok": shared}
	for _, c := range clients {
		first, ok := want[c.name]
		if !ok {
			if c.skills != nil || c.personas != nil {
				t.Errorf("%s lists skill folders no documentation confirms", c.name)
			}
			continue
		}
		if c.skills == nil || len(c.skills()) == 0 || c.skills()[0] != first {
			t.Errorf("%s does not read skills first from %s", c.name, first)
		}
	}
	cursor := clientNamed(t, "cursor")
	if cursor.requireSkills == nil || !slices.Equal(cursor.requireSkills(), []string{cursorOwn}) {
		t.Errorf("cursor require_skills = %v, want [%s]", cursor.requireSkills(), cursorOwn)
	}
	if got := cursor.skills(); !slices.Contains(got, cursorOwn) {
		t.Errorf("cursor skills %v omit its own folder", got)
	}
	// Personas (ADR 0171): Markdown for Claude Code and Cursor, which also
	// reads Claude Code's folder; TOML for Codex. No other client's
	// subagent folder is documented.
	t.Setenv("CODEX_HOME", "")
	claudeAgents := filepath.Join(home, ".claude", "agents")
	personas := map[string][]string{"claude-code": {claudeAgents},
		"cursor": {filepath.Join(home, ".cursor", "agents"), claudeAgents},
		"codex":  {filepath.Join(home, ".codex", "agents")}}
	formats := map[string]string{"codex": "codex"}
	for _, c := range clients {
		want, ok := personas[c.name]
		if !ok {
			if c.personas != nil || c.personaFormat != "" {
				t.Errorf("%s lists persona folders no documentation confirms", c.name)
			}
			continue
		}
		var got []string
		if c.personas != nil {
			got = c.personas()
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s personas folders = %v, want %v", c.name, got, want)
		}
		if c.personaFormat != formats[c.name] {
			t.Errorf("%s persona format = %q, want %q", c.name, c.personaFormat, formats[c.name])
		}
	}
}

// A client registered in a WSL profile reads the same folders in that
// profile's home, which imprint clients --json reports as \\wsl.localhost
// paths for the registry to write into (ADR 0301).
func TestClientsListTheirFoldersInRecordedWSLProfiles(t *testing.T) {
	profile := wslProfile{Distribution: "Ubuntu-26.04", Home: "/home/alex", ClaudeHome: "/home/alex/.claude",
		CodexHome: "/home/alex/.codex", CursorHome: "/home/alex/.cursor", CopilotHome: "/home/alex/.copilot",
		GrokHome: "/home/alex/.grok", OpenCodeHome: "/home/alex/.config/opencode"}
	records := []wslRegistration{{Profile: profile, Target: "cursor"}, {Profile: profile, Target: "claude-code"},
		{Profile: profile, Target: "codex"}, {Profile: profile, Target: "cline"},
		{Profile: profile, Target: "grok"}, {Profile: profile, Target: "opencode"},
		{Profile: profile, Target: "cursor"}} // A duplicate record lists the profile once.
	unc := func(p string) string { return `\\wsl.localhost\Ubuntu-26.04` + strings.ReplaceAll(p, "/", `\`) }
	want := map[string]wslFolders{
		"cursor": {Distribution: "Ubuntu-26.04", Label: "Cursor in WSL Ubuntu-26.04",
			Skills: []string{unc("/home/alex/.agents/skills"), unc("/home/alex/.cursor/skills"),
				unc("/home/alex/.claude/skills"), unc("/home/alex/.codex/skills")},
			RequireSkills: []string{unc("/home/alex/.cursor/skills")},
			Personas:      []string{unc("/home/alex/.cursor/agents"), unc("/home/alex/.claude/agents")}},
		"claude-code": {Distribution: "Ubuntu-26.04", Label: "Claude Code in WSL Ubuntu-26.04",
			Skills: []string{unc("/home/alex/.claude/skills")}, Personas: []string{unc("/home/alex/.claude/agents")}},
		"codex": {Distribution: "Ubuntu-26.04", Label: "Codex in WSL Ubuntu-26.04",
			Skills: []string{unc("/home/alex/.agents/skills")}, Personas: []string{unc("/home/alex/.codex/agents")}},
		"grok": {Distribution: "Ubuntu-26.04", Label: "Grok in WSL Ubuntu-26.04",
			Skills: []string{unc("/home/alex/.agents/skills"), unc("/home/alex/.grok/skills")}},
		"opencode": {Distribution: "Ubuntu-26.04", Label: "OpenCode in WSL Ubuntu-26.04",
			Skills: []string{unc("/home/alex/.agents/skills"), unc("/home/alex/.config/opencode/skills"), unc("/home/alex/.claude/skills")}},
	}
	if got := wslPlaces("cursor", records); !slices.Equal(got, []string{"WSL Ubuntu-26.04"}) {
		t.Errorf("imprint clients names Cursor's WSL profiles %v", got)
	}
	for _, c := range clients {
		got := wslClientFolders(c, records)
		expected, ok := want[c.name]
		if !ok {
			if len(got) != 0 {
				t.Errorf("%s lists WSL folders: %v", c.name, got)
			}
			continue
		}
		if len(got) != 1 || !reflect.DeepEqual(got[0], expected) {
			t.Errorf("%s WSL folders = %+v, want %+v", c.name, got, expected)
		}
	}
	// A custom user is named; a Cursor home the probe did not find drops only
	// that folder from skills and require_skills, not the others under Home.
	custom := profile
	custom.CursorHome = ""
	got := wslClientFolders(clientNamed(t, "cursor"), []wslRegistration{{Profile: custom, User: "bob", Target: "cursor"}})
	if len(got) != 1 || got[0].User != "bob" || got[0].Label != "Cursor in WSL Ubuntu-26.04 (bob)" ||
		!slices.Equal(got[0].Skills, []string{unc("/home/alex/.agents/skills"), unc("/home/alex/.claude/skills"),
			unc("/home/alex/.codex/skills")}) || len(got[0].RequireSkills) != 0 ||
		!slices.Equal(got[0].Personas, []string{unc("/home/alex/.claude/agents")}) {
		t.Errorf("custom profile = %+v", got)
	}
	// Two users in one distribution are distinct destinations, even when a
	// probe left them with the same folder list.
	same := wslClientFolders(clientNamed(t, "codex"), []wslRegistration{
		{Profile: profile, Target: "codex"},
		{Profile: profile, User: "bob", Target: "codex"},
	})
	if len(same) != 2 || same[0].User != "" || same[1].User != "bob" {
		t.Errorf("default and bob should both list: %+v", same)
	}
	if got := wslClientFolders(clientNamed(t, "codex"), nil); got != nil {
		t.Errorf("no records gave %v", got)
	}
}

// A missing registrations journal is an empty list; a malformed one is an
// error Clients must surface so apply does not clean known WSL folders.
func TestWSLRegistrationDiscoveryErrors(t *testing.T) {
	project := t.TempDir()
	records, err := readWSLRegistrations(project)
	if err != nil || records != nil {
		t.Fatalf("missing journal: records=%v err=%v", records, err)
	}
	if err := os.WriteFile(wslRegistrationFile(project), []byte("[]\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	records, err = readWSLRegistrations(project)
	if err != nil || len(records) != 0 {
		t.Fatalf("empty journal: records=%v err=%v", records, err)
	}
	if err := os.WriteFile(wslRegistrationFile(project), []byte("{not-json\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := readWSLRegistrations(project); err == nil {
		t.Fatal("malformed journal returned no error")
	}
}

func clientNamed(t *testing.T, name string) client {
	t.Helper()
	for _, c := range clients {
		if c.name == name {
			return c
		}
	}
	t.Fatalf("no client %s", name)
	return client{}
}
