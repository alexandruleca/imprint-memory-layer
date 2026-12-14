package cmd

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

// claudeEntry is Claude Code's user registration of a runtime in project.
func claudeEntry(project string) map[string]any {
	return map[string]any{"type": "stdio", "command": "/Users/a/.local/share/imprint/.venv/bin/python",
		"args": []any{"-m", "imprint"}, "env": map[string]any{"PYTHONPATH": project}}
}

func writeClaudeJSON(t *testing.T, home string, entry map[string]any) {
	t.Helper()
	data, err := json.Marshal(map[string]any{"mcpServers": map[string]any{"imprint": entry}})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(home, ".claude.json"), data, 0644); err != nil {
		t.Fatal(err)
	}
}

func TestFormerProjectIsThePackagesRuntimeInImprintApp(t *testing.T) {
	if got := formerProject(packageProject); got != legacyPackageProject {
		t.Fatalf("formerProject(%q) = %q, want %q", packageProject, got, legacyPackageProject)
	}
	if got := formerProject(packageProject + "/"); got != legacyPackageProject {
		t.Fatalf("a trailing slash changed the answer: %q", got)
	}
	for _, project := range []string{"/Users/a/.local/share/imprint", legacyPackageProject, "/Applications/Other.app/Contents/Resources/imprint"} {
		if got := formerProject(project); got != "" {
			t.Fatalf("formerProject(%q) = %q, want none", project, got)
		}
	}
}

func TestAnEntryInImprintAppBelongsToThePackagesRuntime(t *testing.T) {
	legacy := claudeEntry(legacyPackageProject)
	if !belongsToRuntime(legacy, packageProject) {
		t.Fatal("the registration an earlier package wrote is not this runtime's, so uninstall would leave it")
	}
	if belongsToRuntime(legacy, "/Users/a/src/imprint-memory-layer") {
		t.Fatal("a checkout claimed the package's registration")
	}
	if belongsToRuntime(claudeEntry("/Users/a/src/imprint-memory-layer"), packageProject) {
		t.Fatal("the package claimed a checkout's registration")
	}
}

func TestClaudeNamesFormerProjectOnlyForTheOldPackagePath(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("CLAUDE_CONFIG_DIR", "")

	if claudeNamesFormerProject(packageProject) {
		t.Fatal("no registration, yet setup would replace one")
	}
	writeClaudeJSON(t, home, claudeEntry(legacyPackageProject))
	if !claudeNamesFormerProject(packageProject) {
		t.Fatal("setup would keep Claude Code's registration in Imprint.app")
	}
	if claudeNamesFormerProject("/Users/a/src/imprint-memory-layer") {
		t.Fatal("another runtime's setup would replace the package's registration")
	}
	writeClaudeJSON(t, home, claudeEntry(packageProject))
	if claudeNamesFormerProject(packageProject) {
		t.Fatal("setup would register Claude Code again although it names Istaryo.app")
	}
}

func TestNamedInFilesFindsPathsUnderTheLinkOnly(t *testing.T) {
	dir := t.TempDir()
	write := func(name, content string) string {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(content), 0644); err != nil {
			t.Fatal(err)
		}
		return p
	}
	link := "/Applications/Imprint.app"
	plain := write("plain.json", `{"env":{"PYTHONPATH":"/Applications/Istaryo.app/Contents/Resources/imprint"}}`)
	sibling := write("sibling", `alias imprint="/Applications/Imprint.app-old/bin/imprint"`)
	missing := filepath.Join(dir, "missing.json")
	if namedInFiles(link, []string{"", missing, plain, sibling}) {
		t.Fatal("files that name nothing under the link kept it")
	}
	hooks := write("settings.json", `{"hooks":{"PreToolUse":[{"command":"python '/applications/IMPRINT.app/Contents/Resources/imprint/imprint/hook_entry.py' pre-read"}]}}`)
	if !namedInFiles(link, []string{plain, hooks}) {
		t.Fatal("a hook that runs through the link did not keep it")
	}
	if !namedInFiles(link, []string{dir}) {
		t.Fatal("a file that cannot be read did not keep the link")
	}
}

// SetupClaudeCode replaces the registration an earlier package wrote in
// Imprint.app, and leaves one that already names Istaryo.app.
func TestSetupClaudeCodeMovesTheRegistrationOutOfImprintApp(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the fake claude is a shell script")
	}
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	bin := t.TempDir()
	calls := filepath.Join(bin, "calls")
	fake := "#!/bin/sh\necho \"$*\" >> '" + calls + "'\n[ \"$1 $2\" = \"mcp list\" ] && echo 'imprint: python -m imprint - Connected'\nexit 0\n"
	if err := os.WriteFile(filepath.Join(bin, "claude"), []byte(fake), 0755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	backend := func() backendPaths {
		return backendPaths{ProjectDir: packageProject, VenvPython: "/bin/true", DataDir: filepath.Join(home, "data")}
	}

	run := func() string {
		t.Helper()
		_ = os.Remove(calls)
		SetupClaudeCode(backend)
		data, _ := os.ReadFile(calls)
		return string(data)
	}

	writeClaudeJSON(t, home, claudeEntry(legacyPackageProject))
	got := run()
	remove := strings.Index(got, "mcp remove --scope user imprint\n")
	add := strings.Index(got, "mcp add --scope user imprint -e PYTHONPATH="+packageProject+" -- /bin/true -m imprint\n")
	if remove < 0 || add < remove {
		t.Fatalf("the registration in Imprint.app was not replaced; claude ran:\n%s", got)
	}

	writeClaudeJSON(t, home, claudeEntry(packageProject))
	if got := run(); strings.Contains(got, "mcp remove") || strings.Contains(got, "mcp add") {
		t.Fatalf("a registration that names Istaryo.app was replaced; claude ran:\n%s", got)
	}
}
