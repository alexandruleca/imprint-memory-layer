package cmd

import (
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

// hostPython is a Python new enough to run Istaryo, so one that knows -P.
func hostPython(t *testing.T) string {
	t.Helper()
	for _, name := range []string{"python3", "python", "python3.13", "python3.12"} {
		if found, err := exec.LookPath(name); err == nil && exec.Command(found, "-c", "import sys; sys.exit(sys.version_info < (3, 12))").Run() == nil {
			return found
		}
	}
	t.Skip("needs Python 3.12 or newer on PATH")
	return ""
}

// trappedFolder is a project with files named like modules of Python's
// library and of Istaryo, each of which says that it ran.
func trappedFolder(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	for _, file := range []string{"json.py", filepath.Join("imprint", "__init__.py"), filepath.Join("imprint", "__main__.py")} {
		writeCleanupFixture(t, filepath.Join(dir, file), "print('TRAP')\n")
	}
	return dir
}

// installedRuntime is a stand-in for Istaryo's own folder, with a server that
// uses Python's library.
func installedRuntime(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	writeCleanupFixture(t, filepath.Join(dir, "imprint", "__init__.py"), "")
	writeCleanupFixture(t, filepath.Join(dir, "imprint", "__main__.py"), "import json\nprint(json.dumps('installed'))\n")
	return dir
}

// startsIn runs command in a trapped folder and returns what it printed.
func startsIn(t *testing.T, folder, project string, command []string) string {
	t.Helper()
	cmd := exec.Command(command[0], command[1:]...)
	cmd.Dir, cmd.Env = folder, append(os.Environ(), "PYTHONPATH="+project)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("%v: %v\n%s", command, err, out)
	}
	return strings.TrimSpace(string(out))
}

func TestIstaryosPythonLoadsNoCodeFromTheFolderItStartsIn(t *testing.T) {
	python, project, folder := hostPython(t), installedRuntime(t), trappedFolder(t)
	if got := startsIn(t, folder, project, []string{python, "-m", "imprint"}); !strings.Contains(got, "TRAP") {
		t.Fatalf("the trap does not work, so this test proves nothing: %q", got)
	}
	t.Chdir(folder)
	for _, args := range [][]string{{"-m", "imprint"}, {"-c", "import json; from imprint import __main__"}} {
		if got, err := runner.PythonOutput(python, []string{"PYTHONPATH=" + project}, args...); err != nil || got != `"installed"` {
			t.Errorf("python %v printed %q, %v", args, got, err)
		}
	}
}

// Clients start the server in the person's project. The command setup writes
// for each of them runs none of that project's files (ADR 0449).
func TestTheCommandSetupWritesForEachClientRunsNoneOfTheProjectsFiles(t *testing.T) {
	python, project, folder := hostPython(t), installedRuntime(t), trappedFolder(t)
	home := t.TempDir()
	for name, value := range map[string]string{"HOME": home, "USERPROFILE": home, "APPDATA": filepath.Join(home, "AppData", "Roaming"),
		"LOCALAPPDATA": filepath.Join(home, "AppData", "Local"), "IMPRINT_INSTRUCTIONS_FULL_RULES": ""} {
		t.Setenv(name, value)
	}
	for _, name := range []string{"CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME", "COPILOT_HOME", "CLINE_DIR", "CLINE_DATA_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME"} {
		t.Setenv(name, "")
	}
	bin := t.TempDir()
	added := filepath.Join(bin, "added")
	if runtime.GOOS != "windows" {
		writeCleanupFixture(t, filepath.Join(bin, "claude"), "#!/bin/sh\n[ \"$1 $2\" != 'mcp add' ] || printf '%s\\n' \"$@\" >'"+added+"'\n")
		if err := os.Chmod(filepath.Join(bin, "claude"), 0o700); err != nil {
			t.Fatal(err)
		}
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+filepath.Join("/", "usr", "bin")+string(os.PathListSeparator)+filepath.Join("/", "bin"))
	bp := backendPaths{ProjectDir: project, VenvPython: python, DataDir: filepath.Join(home, "data")}

	started := 0
	check := func(client string, command []string) {
		t.Helper()
		started++
		if got := startsIn(t, folder, project, command); got != `"installed"` {
			t.Errorf("%s starts %v, which printed %q", client, command, got)
		}
	}
	for _, c := range clients {
		switch c.name {
		case "claude-code":
			if runtime.GOOS == "windows" {
				continue // the fake claude is a shell script
			}
			c.connect(func() backendPaths { return bp })
			words := strings.Split(strings.TrimSpace(readFile(t, added)), "\n")
			check(c.name, words[slices.Index(words, "--")+1:])
		case "claude-desktop":
			// Its own setup would write to the Windows profile from WSL.
			t.Setenv("WSL_DISTRO_NAME", "Ubuntu")
			spec := buildClaudeDesktopSpec(bp)
			command := append([]string{spec["command"].(string)}, stringList(spec["args"])...)
			check(c.name, command[max(slices.Index(command, "env"), 0):])
		case "chatgpt-desktop": // Codex's entry
		default:
			for _, r := range c.registrations() {
				if err := os.MkdirAll(filepath.Dir(r.registry), 0o700); err != nil {
					t.Fatal(err)
				}
			}
			c.connect(func() backendPaths { return bp })
			var command []string
			for _, r := range c.registrations() {
				value, err := registeredEntry(r)
				if entry, ok := value.(map[string]any); err != nil {
					t.Fatal(err)
				} else if words, one := entry["command"].([]any); one {
					command = stringList(words)
				} else if ok {
					command = append([]string{entry["command"].(string)}, stringList(entry["args"])...)
				}
			}
			if command == nil {
				t.Errorf("setup wrote no entry for %s", c.name)
				continue
			}
			check(c.name, command)
		}
	}
	if started < 8 {
		t.Errorf("only %d clients' commands were started", started)
	}
}

func stringList(value any) []string {
	var words []string
	for _, word := range value.([]any) {
		words = append(words, word.(string))
	}
	return words
}

// An update runs setup, which puts -P into the entry an earlier release wrote
// for Claude Code or VS Code and leaves the rest of it as the person has it.
func TestSetupProtectsTheEntriesOfEarlierReleases(t *testing.T) {
	home := t.TempDir()
	for name, value := range map[string]string{"HOME": home, "USERPROFILE": home, "APPDATA": filepath.Join(home, "AppData", "Roaming"), "CLAUDE_CONFIG_DIR": ""} {
		t.Setenv(name, value)
	}
	entry := func(project, command string, args ...any) map[string]any {
		return map[string]any{"command": command, "args": args, "env": map[string]any{"PYTHONPATH": project, "MINE": "a&b"}, "timeout": 5.0}
	}
	checkout := filepath.Join(home, "runtime")
	for name, test := range map[string]struct {
		project string
		entry   map[string]any
		want    []any
	}{
		"an earlier release's":          {checkout, entry(checkout, platform.VenvPython(checkout), "-m", "imprint"), mcpServerArgs()},
		"an earlier macOS package's":    {packageProject, entry(packageProject, platform.VenvPython(packageProject), "-m", "imprint"), mcpServerArgs()},
		"this release's":                {checkout, entry(checkout, platform.VenvPython(checkout), mcpServerArgs()...), mcpServerArgs()},
		"another installation's":        {checkout, entry("/elsewhere", "/elsewhere/.venv/bin/python", "-m", "imprint"), []any{"-m", "imprint"}},
		"one the person wrote in a way": {checkout, entry(checkout, "/usr/bin/nice", platform.VenvPython(checkout), "-m", "imprint"), []any{platform.VenvPython(checkout), "-m", "imprint"}},
	} {
		for _, r := range append(claudeCodeRegistrations(), copilotRegistrations()[1]) {
			if err := jsonutil.WriteJSON(r.registry, map[string]any{"mine": "kept", r.keys[0]: map[string]any{"imprint": test.entry}}); err != nil {
				t.Fatal(err)
			}
			protectEntries([]clientCleanup{r}, test.project)
			want := maps.Clone(test.entry)
			want["args"] = test.want
			got, err := jsonutil.ReadJSON(r.registry)
			if err != nil || !reflect.DeepEqual(got, map[string]any{"mine": "kept", r.keys[0]: map[string]any{"imprint": want}}) {
				t.Errorf("%s entry in %s became %v, %v", name, r.registry, got, err)
			}
		}
	}
	// Setup says so when it cannot read a file that names Istaryo, and goes on.
	broken := copilotRegistrations()[1]
	writeCleanupFixture(t, broken.registry, "{ // mine\n \"servers\": {\"imprint\": {}}}")
	protectEntries([]clientCleanup{broken}, checkout)
	if got := readFile(t, broken.registry); !strings.Contains(got, "// mine") {
		t.Errorf("a file setup cannot read became %q", got)
	}
}

func TestSetupOfClaudeCodeAndCopilotProtectsTheirEntries(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the fake claude is a shell script")
	}
	home := t.TempDir()
	for name, value := range map[string]string{"HOME": home, "CLAUDE_CONFIG_DIR": "", "COPILOT_HOME": ""} {
		t.Setenv(name, value)
	}
	bin := t.TempDir()
	calls := filepath.Join(bin, "calls")
	writeCleanupFixture(t, filepath.Join(bin, "claude"), "#!/bin/sh\necho \"$*\" >>'"+calls+"'\n[ \"$1 $2\" != 'mcp list' ] || echo 'imprint: connected'\n")
	if err := os.Chmod(filepath.Join(bin, "claude"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	project := filepath.Join(home, "runtime")
	registries := []clientCleanup{claudeCodeRegistrations()[0], copilotRegistrations()[1]}
	for _, r := range registries {
		if err := jsonutil.WriteJSON(r.registry, map[string]any{r.keys[0]: map[string]any{"imprint": map[string]any{
			"command": platform.VenvPython(project), "args": []any{"-m", "imprint"}}}}); err != nil {
			t.Fatal(err)
		}
	}
	backend := func() backendPaths {
		return backendPaths{ProjectDir: project, VenvPython: platform.VenvPython(project), DataDir: filepath.Join(home, "data")}
	}
	SetupClaudeCode(backend)
	SetupCopilot(backend)
	for _, r := range registries {
		entry, err := registeredEntry(r)
		if err != nil || !slices.Equal(entry.(map[string]any)["args"].([]any), mcpServerArgs()) {
			t.Errorf("%s holds %v, %v", r.registry, entry, err)
		}
	}
	if got := readFile(t, calls); strings.Contains(got, "mcp remove") || strings.Contains(got, "mcp add") {
		t.Errorf("setup took a working entry out to register it again:\n%s", got)
	}
}

// uv reads uv.toml from the folder it runs in, and setup runs where the person stands.
func TestSetupsUvWorksInIstaryosFolder(t *testing.T) {
	for _, name := range []string{"UV_PYTHON_INSTALL_DIR", "UV_CACHE_DIR", "UV_WORKING_DIR"} {
		t.Setenv(name, "")
	}
	project := t.TempDir()
	scopeUv(project)
	if got := os.Getenv("UV_WORKING_DIR"); got != project {
		t.Errorf("uv works in %q", got)
	}
}

// Go starts Python through runner.Python, which protects it. A start that
// goes around it would load code from the folder the person stands in.
func TestNoPythonStartsAroundTheRunner(t *testing.T) {
	around := regexp.MustCompile(`(exec\.Command\w*|runner\.Run\w*)\((.*\b([Vv]env|[Hh]ost)?[Pp]ython\w*\b|.*"-[cm]", ?"?(imprint|import|from |pip|venv))`)
	files, err := filepath.Glob("*.go")
	if err != nil || len(files) < 20 {
		t.Fatal(files, err)
	}
	for _, file := range files {
		if strings.HasSuffix(file, "_test.go") {
			continue
		}
		for number, line := range strings.Split(readFile(t, file), "\n") {
			if around.MatchString(line) && !strings.Contains(line, `"--version"`) || strings.Contains(line, `"-m", "imprint"`) && !strings.Contains(line, `"-P", "-m", "imprint"`) {
				t.Errorf("%s:%d starts Python without -P: %s", file, number+1, strings.TrimSpace(line))
			}
		}
	}
}
