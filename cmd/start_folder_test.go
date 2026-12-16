package cmd

import (
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"testing"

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
// for each of them runs none of that project's files (ADR 0448).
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

// An update runs setup, which gives Claude Code the protected command in place
// of the one an earlier release registered, and keeps what the person added.
func TestSetupRegistersClaudeCodeAgainWhenItStartsTheServerUnprotected(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	project := filepath.Join(home, "runtime")
	python := filepath.Join(project, ".venv", "bin", "python")
	entry := func(command string, args ...any) map[string]any {
		return map[string]any{"type": "stdio", "command": command, "args": args, "env": map[string]any{"PYTHONPATH": project, "MINE": "kept"}}
	}
	for name, test := range map[string]struct {
		entry map[string]any
		want  bool
	}{
		"an earlier release's":      {entry(python, "-m", "imprint"), true},
		"this release's":            {entry(python, mcpServerArgs()...), false},
		"another installation's":    {entry("/elsewhere/python", "-m", "imprint"), false},
		"one the person wrote anew": {entry("/usr/bin/nice", python, "-m", "imprint"), false},
	} {
		writeClaudeJSON(t, home, test.entry)
		env, got := unprotectedClaudeEntry(project)
		if got != test.want || got && env["MINE"] != "kept" {
			t.Errorf("%s entry: %v, %v", name, got, env)
		}
	}
	if runtime.GOOS == "windows" {
		return // the fake claude is a shell script
	}
	bin := t.TempDir()
	calls := filepath.Join(bin, "calls")
	writeCleanupFixture(t, filepath.Join(bin, "claude"), "#!/bin/sh\necho \"$*\" >>'"+calls+"'\n[ \"$1 $2\" != 'mcp list' ] || echo 'imprint: connected'\n")
	if err := os.Chmod(filepath.Join(bin, "claude"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	writeClaudeJSON(t, home, entry(python, "-m", "imprint"))
	SetupClaudeCode(func() backendPaths {
		return backendPaths{ProjectDir: project, VenvPython: python, DataDir: filepath.Join(home, "data")}
	})
	got := readFile(t, calls)
	remove := strings.Index(got, "mcp remove --scope user imprint\n")
	add := strings.Index(got, "mcp add --scope user imprint -e PYTHONPATH="+project+" -e MINE=kept -- "+python+" -P -m imprint\n")
	if remove < 0 || add < remove {
		t.Fatalf("claude ran:\n%s", got)
	}
}

// Go starts Python through runner.Python, which protects it. A start that
// goes around it would load code from the folder the person stands in.
func TestNoPythonStartsAroundTheRunner(t *testing.T) {
	around := regexp.MustCompile(`(exec\.Command|runner\.Run\w*)\([^\n]*"-[cm]", ?"?(imprint|import|from |pip|venv)`)
	files, err := filepath.Glob("*.go")
	if err != nil || len(files) < 20 {
		t.Fatal(files, err)
	}
	for _, file := range files {
		if strings.HasSuffix(file, "_test.go") {
			continue
		}
		for number, line := range strings.Split(readFile(t, file), "\n") {
			if around.MatchString(line) || strings.Contains(line, `"-m", "imprint"`) && !strings.Contains(line, `"-P", "-m", "imprint"`) {
				t.Errorf("%s:%d starts Python without -P: %s", file, number+1, strings.TrimSpace(line))
			}
		}
	}
}
