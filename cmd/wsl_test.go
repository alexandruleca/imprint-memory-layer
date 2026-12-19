package cmd

import (
	"encoding/json"
	"errors"
	"fmt"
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
)

func TestWSLDiscoveryUsesExplicitDistroAndSkipsDocker(t *testing.T) {
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		if strings.Join(args, " ") == "--list --quiet" {
			return "Ubuntu\r\ndocker-desktop\r\n", nil
		}
		if args[0] != "--distribution" || args[1] != "Ubuntu" {
			t.Fatalf("unsafe discovery: %v", args)
		}
		return "/home/test\n/home/test/.claude\n/home/test/.codex\n/home/test/.claude.json\n\n\n\n", nil
	}
	listing := listWSL(t.TempDir())
	if len(listing.Distributions) != 1 || listing.Distributions[0].Distribution != "Ubuntu" || listing.Distributions[0].Error != "" {
		t.Fatalf("wrong profiles: %+v", listing)
	}
	if decodeWSL([]byte{'U', 0, 'b', 0, 'u', 0, 'n', 0, 't', 0, 'u', 0}) != "Ubuntu" {
		t.Fatal("UTF-16 list not decoded")
	}
	for _, name := range []string{"../Ubuntu", "bad|name", "bad\nname", `bad\name`, ""} {
		if validDistro(name) {
			t.Fatalf("accepted %q", name)
		}
	}
}

func TestWSLProfilesPreserveSettingsAndRemainIdempotent(t *testing.T) {
	for _, target := range []string{"claude-code", "codex"} {
		t.Run(target, func(t *testing.T) {
			root := t.TempDir()
			home := "/home/test's profile"
			p := wslProfile{Distribution: "Ubuntu", Home: home, ClaudeHome: home + "/.claude", CodexHome: home + "/.codex"}
			local := func(value string) string {
				return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
			}
			for _, dir := range []string{p.ClaudeHome, p.CodexHome} {
				if err := os.MkdirAll(local(dir), 0700); err != nil {
					t.Fatal(err)
				}
			}
			hooksFile := path.Join(p.ClaudeHome, "settings.json")
			rules := path.Join(p.ClaudeHome, "CLAUDE.md")
			if target == "codex" {
				hooksFile = path.Join(p.CodexHome, "hooks.json")
				rules = path.Join(p.CodexHome, "AGENTS.md")
				if err := os.WriteFile(local(path.Join(p.CodexHome, "config.toml")), []byte("# keep\nmodel = \"custom\"\n[mcp_servers.other]\ncommand = \"other\"\n"), 0600); err != nil {
					t.Fatal(err)
				}
			} else {
				if err := os.WriteFile(local(path.Join(home, ".claude.json")), []byte(`{"theme":"custom","mcpServers":{"other":{"command":"other"}}}`), 0600); err != nil {
					t.Fatal(err)
				}
			}
			if err := os.WriteFile(local(hooksFile), []byte(`{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"unrelated-hook"}]}]},"custom":true}`), 0600); err != nil {
				t.Fatal(err)
			}
			os.WriteFile(local(rules), []byte("User-authored guidance.\n"), 0600)
			bp := backendPaths{ProjectDir: `C:\User's Imprint`, VenvPython: `C:\User's Imprint\.venv\Scripts\python.exe`, DataDir: `C:\memory store`}
			apply := func() {
				t.Helper()
				if err := applyWSLProfile(p, bp, target, local, func(string) error { return nil }); err != nil {
					t.Fatal(err)
				}
			}
			apply()
			first, _ := os.ReadFile(local(hooksFile))
			apply()
			second, _ := os.ReadFile(local(hooksFile))
			if string(first) != string(second) {
				t.Fatal("registration is not idempotent")
			}
			if !strings.Contains(string(second), "unrelated-hook") || !strings.Contains(string(second), "imprint-wsl") {
				t.Fatal("lost unrelated hook")
			}
			content, _ := os.ReadFile(local(rules))
			if !strings.Contains(string(content), "User-authored guidance.") {
				t.Fatal("lost user instructions")
			}
			if target == "codex" {
				content, _ := os.ReadFile(local(path.Join(p.CodexHome, "config.toml")))
				if !strings.Contains(string(content), "[mcp_servers.other]") {
					t.Fatal("lost other MCP server")
				}
			} else {
				data, err := jsonutil.ReadJSON(local(path.Join(home, ".claude.json")))
				if err != nil {
					t.Fatal(err)
				}
				if data["theme"] != "custom" {
					t.Fatal("lost custom settings")
				}
			}
			// Relocation replaces the owned hook instead of accumulating old bridges.
			bp.ProjectDir = `D:\Relocated Imprint`
			apply()
			data, err := jsonutil.ReadJSON(local(hooksFile))
			if err != nil {
				t.Fatal(err)
			}
			encoded, _ := json.Marshal(data)
			if strings.Count(string(encoded), "imprint-wsl' hook stop") != 1 {
				t.Fatalf("duplicate stop hook: %s", encoded)
			}
			// Claude Code's and Codex's notice hooks, on each prompt and after
			// each tool call, are one script beside the launcher (ADRs 0212,
			// 0240, 0275).
			prompt := path.Join(path.Dir(hooksFile), "imprint-prompt")
			if strings.Count(string(encoded), "imprint-prompt'\"") != 1 || strings.Count(string(encoded), "imprint-prompt' PostToolUse\"") != 1 ||
				!strings.Contains(string(encoded), "UserPromptSubmit") {
				t.Fatalf("%s notice hooks: %s", target, encoded)
			}
			script, err := os.ReadFile(local(prompt))
			if err != nil || !strings.Contains(string(script), wslBridgeMarker) || !strings.Contains(string(script), filepath.Join(`D:\Relocated Imprint`, "imprint", "prompt_notices.sh")) {
				t.Fatalf("prompt script: %s %v", script, err)
			}
			if want := map[string]int{"claude-code": 1, "codex": 0}[target]; strings.Count(string(encoded), "imprint-prompt' PostToolUseFailure") != want {
				t.Fatalf("%s after a failed tool call: %s", target, encoded)
			}
			// Claude Code's permission prompts (ADR 0249) and Codex's approval
			// requests (ADR 0515) reach the Windows dashboard through the
			// launcher, once each after two setups.
			action := map[string]string{"claude-code": "permission-request", "codex": "codex-permission-request"}[target]
			timeout := map[string]int{"claude-code": hooks.PermissionRequestTimeout, "codex": hooks.CodexPermissionRequestTimeout}[target]
			if strings.Count(string(encoded), "imprint-wsl' hook "+action+"\"") != 1 || strings.Count(string(encoded), "\"PermissionRequest\"") != 1 ||
				strings.Count(string(encoded), "permission-request") != 1 || !strings.Contains(string(encoded), fmt.Sprintf("\"timeout\":%d", timeout)) {
				t.Fatalf("%s permission hook: %s", target, encoded)
			}
			if err := removeWSLProfile(p, target, local); err != nil {
				t.Fatal(err)
			}
			remaining, _ := os.ReadFile(local(hooksFile))
			if !strings.Contains(string(remaining), "unrelated-hook") || strings.Contains(string(remaining), "imprint-wsl") ||
				strings.Contains(string(remaining), "imprint-prompt") {
				t.Fatal("removal must retain unrelated hooks")
			}
			if _, err := os.Stat(local(prompt)); !os.IsNotExist(err) {
				t.Fatalf("prompt script left behind: %v", err)
			}
			remaining, _ = os.ReadFile(local(rules))
			if !strings.Contains(string(remaining), "User-authored guidance.") || strings.Contains(string(remaining), "IMPRINT") {
				t.Fatal("removal must retain user-authored instructions")
			}
		})
	}
}

func TestWSLLauncherPassesPhysicalDirectory(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("the launcher runs in the distribution")
	}
	root := t.TempDir()
	real := filepath.Join(root, "real project")
	link := filepath.Join(root, "linked project")
	if err := os.Mkdir(real, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(real, link); err != nil {
		t.Fatal(err)
	}
	// Stub only wslpath and the Windows interpreter. Let sh decide what
	// $PWD and pwd -P mean when the client enters the project by a link.
	for name, body := range map[string]string{
		"wslpath": "echo \"$2\"",
		"python":  "while [ \"$1\" != --cwd ]; do shift; done; printf %s \"$2\"",
	} {
		if err := os.WriteFile(filepath.Join(root, name), []byte("#!/bin/sh\nset -eu\n"+body+"\n"), 0700); err != nil {
			t.Fatal(err)
		}
	}
	script := wslLauncher(wslProfile{Distribution: "Ubuntu"}, backendPaths{VenvPython: filepath.Join(root, "python")}, "imprint-wsl")
	for _, dir := range []string{real, link} {
		c := exec.Command("sh", "-c", script)
		c.Dir = dir
		c.Env = append(os.Environ(), "PATH="+root+":"+os.Getenv("PATH"), "PWD="+dir)
		if out, err := c.CombinedOutput(); err != nil || string(out) != real {
			t.Fatalf("from %s got %q, %v; want %q", dir, out, err, real)
		}
	}
}

func TestWSLLauncherShellSyntaxAndDataIsolation(t *testing.T) {
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/test"}
	bp := backendPaths{ProjectDir: `C:\with ' apostrophe`, VenvPython: `C:\with ' apostrophe\python.exe`, DataDir: `C:\with spaces\data`}
	script := wslLauncher(p, bp, "imprint-wsl")
	for _, part := range []string{"wslpath -u", "exec \"$python\"", "--data-dir", "cwd=$(pwd -P)", "--cwd \"$cwd\"", "\"$@\"",
		// Claude Code's conversation, so the Windows server holds claims as it (ADR 0210).
		"--client-session \"${CLAUDE_CODE_SESSION_ID:-${IMPRINT_CLIENT_SESSION:-}}\"",
		// Claude Code's inbox reaches the Windows server, which relays messages to it (ADR 0245).
		// and a Dispatched run's marker, so its hooks leave its calls alone (ADR 0277),
		// and what Grok's entry says of its session (ADR 0446).
		"export WSLENV=\"${WSLENV:+$WSLENV:}CLAUDE_CODE_MESSAGING_SOCKET:CLAUDE_CODE_MESSAGING_TOKEN:CLAUDE_CODE_ENTRYPOINT:CLAUDE_CODE_SESSION_ATTENDED:IMPRINT_DISPATCH_RUN:IMPRINT_WORKSPACE:IMPRINT_CLIENT\"",
		// The launcher's process, whose ancestors hold Cursor's command line (ADR 0277).
		"--client-pid \"$$\""} {
		if !strings.Contains(script, part) {
			t.Fatalf("missing %s", part)
		}
	}
	// Clients name the action; the imprint command is always the bridge's CLI.
	if !strings.HasSuffix(script, `--home '/home/test' "$@"`+"\n") {
		t.Fatalf("launcher fixes an action: %s", script)
	}
	// A registered OpenCode data directory (custom XDG) reaches the idle learner.
	withData := wslLauncher(wslProfile{Distribution: "Ubuntu", Home: "/home/test",
		OpenCodeData: "/home/test/xdg/opencode"}, bp, "imprint-wsl")
	if !strings.Contains(withData, "--opencode-data '/home/test/xdg/opencode'") ||
		!strings.HasSuffix(withData, `--home '/home/test' --opencode-data '/home/test/xdg/opencode' "$@"`+"\n") {
		t.Fatalf("opencode data: %s", withData)
	}
	command := wslLauncher(p, bp, "imprint", "cli")
	if !strings.HasSuffix(command, `--home '/home/test' cli "$@"`+"\n") || !strings.HasPrefix(command, "#!/bin/sh\n"+wslBridgeMarker+" (imprint).\n") {
		t.Fatalf("imprint command: %s", command)
	}
	prompt := wslPromptScript(wslProfile{Distribution: "Lab-1.0"}, bp)
	for _, part := range []string{"#!/bin/sh\n" + wslBridgeMarker + " (imprint-prompt).\n", "script=$(wslpath -u ",
		shellQuote(filepath.Join(bp.ProjectDir, "imprint", "prompt_notices.sh")), `"$(wslpath -u 'C:\with spaces\data')"`, ` 'Lab-1.0'` + "\n"} {
		if !strings.Contains(prompt, part) {
			t.Fatalf("prompt script misses %s: %s", part, prompt)
		}
	}
	// The scripts run in a WSL distribution's shell, so only a Linux sh judges
	// them: macOS's bash 3.2 misreads a case pattern's ")" inside "$(...)".
	if sh, err := exec.LookPath("sh"); err == nil && runtime.GOOS == "linux" {
		for _, script := range []string{script, command, prompt} {
			check := exec.Command(sh, "-n")
			check.Stdin = strings.NewReader(script)
			if out, err := check.CombinedOutput(); err != nil {
				t.Fatalf("%s: %s\n%s", err, out, script)
			}
		}
	}
	if got := wslUNC("Ubuntu", "/home/user/../project"); got != `\\wsl.localhost\Ubuntu\home\project` {
		t.Fatal(got)
	}
}

// Cursor and Grok take a hook's exit of 2 for a refusal of the call it runs
// before, and a shell that cannot read its script exits 2. So a distribution
// whose Windows runtime is gone, or cannot be reached, keeps its calls.
func TestWSLPromptScriptRefusesNothingWithoutTheRuntime(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("the script runs in a WSL distribution's shell")
	}
	dir := t.TempDir()
	write := func(name, content string) string {
		t.Helper()
		file := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(file), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(file, []byte(content), 0755); err != nil {
			t.Fatal(err)
		}
		return file
	}
	wrapper := write("imprint-prompt", wslPromptScript(wslProfile{Distribution: "Lab-1.0"},
		backendPaths{ProjectDir: filepath.Join(dir, "the runtime"), DataDir: filepath.Join(dir, "the data")}))
	run := func(shell, wslpath string) (string, error) {
		t.Helper()
		write("bin/wslpath", "#!/bin/sh\n"+wslpath+"\n")
		child := exec.Command(shell, wrapper, "PreToolUse")
		child.Env = append(os.Environ(), "PATH="+filepath.Join(dir, "bin")+":"+os.Getenv("PATH"))
		out, err := child.CombinedOutput()
		return string(out), err
	}
	for _, shell := range []string{"sh", "bash"} {
		if _, err := exec.LookPath(shell); err != nil {
			continue
		}
		for _, wslpath := range []string{`echo "$2"`, "exit 1"} {
			if out, err := run(shell, wslpath); err != nil || out != "" {
				t.Fatalf("%s without the script, wslpath %q: %q %v", shell, wslpath, out, err)
			}
		}
		script := write("the runtime/imprint/prompt_notices.sh", `echo "$1|$2|$3"`)
		if out, err := run(shell, `echo "$2"`); err != nil || out != filepath.Join(dir, "the data")+"|PreToolUse|Lab-1.0\n" {
			t.Fatalf("%s: %q %v", shell, out, err)
		}
		if err := os.Remove(script); err != nil {
			t.Fatal(err)
		}
	}
}

func TestWSLCommandKeepsAnotherImprintAndLeavesWithTheHomesLastRegistration(t *testing.T) {
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	p := wslProfile{Distribution: "Ubuntu", Home: "/fixture", ClaudeHome: "/fixture/.claude", CodexHome: "/fixture/.codex"}
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	bp := backendPaths{ProjectDir: project, VenvPython: "/python", DataDir: "/data"}
	command := local("/fixture/.local/bin/imprint")
	alias := local("/fixture/.local/bin/istaryo")
	var executable []string
	makeExecutable := func(value string) error {
		executable = append(executable, value)
		return nil
	}
	install := func(bp backendPaths) bool {
		t.Helper()
		installed, err := installWSLCommand(p, bp, local, makeExecutable)
		if err != nil {
			t.Fatal(err)
		}
		return installed
	}
	installAlias := func() aliasLink {
		t.Helper()
		state, err := installWSLAlias(project, p, local, makeExecutable)
		if err != nil {
			t.Fatal(err)
		}
		return state
	}
	if !install(bp) || !install(bp) || installAlias() != aliasLinked {
		t.Fatal("the commands were not installed")
	}
	content, _ := os.ReadFile(command)
	if string(content) != wslLauncher(p, bp, "imprint", "cli") || executable[0] != "/fixture/.local/bin/imprint" {
		t.Fatalf("command %q made executable as %v", content, executable)
	}
	// istaryo is the same bridge command under the product's name.
	content, _ = os.ReadFile(alias)
	if string(content) != wslLauncher(p, bp, "istaryo", "cli") || executable[2] != "/fixture/.local/bin/istaryo" {
		t.Fatalf("alias %q made executable as %v", content, executable)
	}

	// A Linux installation links its own imprint here (install.sh); a user
	// script is just as foreign.
	native := local("/opt/imprint/bin/imprint")
	os.MkdirAll(filepath.Dir(native), 0700)
	os.WriteFile(native, []byte("native binary"), 0700)
	os.Remove(command)
	if err := os.Symlink(native, command); err != nil {
		t.Log("symlinks unavailable:", err)
	} else {
		if install(bp) {
			t.Fatal("replaced a Linux installation's imprint")
		}
		if target, err := os.Readlink(command); err != nil || target != native {
			t.Fatal("the Linux installation's link changed")
		}
		os.Remove(command)
	}
	os.WriteFile(command, []byte("#!/bin/sh\necho mine\n"), 0700)
	if install(bp) {
		t.Fatal("replaced a user's imprint")
	}
	os.Remove(command)
	os.WriteFile(alias, []byte("#!/bin/sh\necho mine\n"), 0700)
	if !install(bp) || installAlias() != aliasForeign {
		t.Fatal("replaced a user's istaryo")
	}
	if content, _ := os.ReadFile(alias); string(content) != "#!/bin/sh\necho mine\n" {
		t.Fatal("changed a user's istaryo")
	}
	os.Remove(alias)

	// The commands stay while any registration in the home remains.
	install(bp)
	installAlias()
	claude := wslRegistration{Profile: p, Target: "claude-code"}
	codex := wslRegistration{Profile: p, Target: "codex"}
	elsewhere := wslRegistration{Profile: wslProfile{Distribution: "Debian", Home: "/fixture", CodexHome: "/fixture/.codex"}, Target: "codex"}
	for _, r := range []wslRegistration{claude, codex, elsewhere} {
		saveWSLRegistration(project, r, false)
	}
	if err := releaseWSLCommand(project, codex, local); err != nil {
		t.Fatal(err)
	}
	saveWSLRegistration(project, codex, true)
	for _, file := range []string{command, alias} {
		if _, err := os.Stat(file); err != nil {
			t.Fatal("removed while Claude Code is registered in the home:", file)
		}
	}
	// Another installation's command is that installation's to remove; this
	// one's istaryo leaves on its own.
	other := bp
	other.ProjectDir = filepath.Join(root, "other-runtime")
	install(other)
	if err := releaseWSLCommand(project, claude, local); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(command); err != nil {
		t.Fatal("removed another installation's command")
	}
	if _, err := os.Stat(alias); !os.IsNotExist(err) {
		t.Fatal("this installation's istaryo outlived the home's last registration")
	}
	install(bp)
	installAlias()
	if err := releaseWSLCommand(project, claude, local); err != nil {
		t.Fatal(err)
	}
	for _, file := range []string{command, alias} {
		if _, err := os.Stat(file); !os.IsNotExist(err) {
			t.Fatal("the command outlived the home's last registration:", file)
		}
	}
	if err := releaseWSLCommand(project, claude, local); err != nil {
		t.Fatal("releasing an absent command:", err)
	}
}

// istaryo in a WSL home runs what the home's imprint runs (ADR 0433): beside
// a Linux installation's imprint it is that installation's, so registration
// neither writes it nor leaves an earlier run's bridge there.
func TestWSLIstaryoFollowsTheHomesImprint(t *testing.T) {
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	p := wslProfile{Distribution: "Ubuntu", Home: "/fixture", CodexHome: "/fixture/.codex"}
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	// imprint wsl setup --python: istaryo must keep that interpreter.
	bp := backendPaths{ProjectDir: project, VenvPython: `D:\Custom\python.exe`, DataDir: "/data"}
	command := local("/fixture/.local/bin/imprint")
	alias := local("/fixture/.local/bin/istaryo")
	var executable []string
	installAlias := func() aliasLink {
		t.Helper()
		state, err := installWSLAlias(project, p, local, func(value string) error {
			executable = append(executable, value)
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		return state
	}
	exists := func(file string) bool {
		_, err := os.Lstat(file)
		return err == nil
	}
	ourAlias := wslLauncher(p, bp, "istaryo", "cli")

	if _, err := installWSLCommand(p, bp, local, func(string) error { return nil }); err != nil {
		t.Fatal(err)
	}
	if state := installAlias(); state != aliasLinked {
		t.Fatal("istaryo beside this runtime's imprint:", state)
	}
	if content, _ := os.ReadFile(alias); string(content) != ourAlias || !slices.Equal(executable, []string{"/fixture/.local/bin/istaryo"}) {
		t.Fatalf("istaryo %q made executable as %v", content, executable)
	}
	if state := installAlias(); state != aliasPresent || len(executable) != 2 {
		t.Fatal("second run:", state, executable)
	}

	// A Linux installation from before istaryo links only imprint; a user's
	// imprint script and another runtime's bridge are as foreign.
	os.MkdirAll(local("/opt/imprint/bin"), 0700)
	os.WriteFile(local("/opt/imprint/bin/imprint"), []byte("native binary"), 0700)
	other := bp
	other.ProjectDir = filepath.Join(root, "other-runtime")
	foreign := map[string]func() error{
		"a user's script": func() error { return os.WriteFile(command, []byte("#!/bin/sh\necho mine\n"), 0700) },
		"another runtime's bridge": func() error {
			return os.WriteFile(command, []byte(wslLauncher(p, other, "imprint", "cli")), 0700)
		},
	}
	if err := os.Symlink(local("/opt/imprint/bin/imprint"), local("/fixture/probe")); err != nil {
		t.Log("symlinks unavailable:", err)
	} else {
		os.Remove(local("/fixture/probe"))
		foreign["a Linux installation's link"] = func() error { return os.Symlink(local("/opt/imprint/bin/imprint"), command) }
	}
	for name, place := range foreign {
		os.Remove(command)
		if err := place(); err != nil {
			t.Fatal(err)
		}
		os.Remove(alias)
		if state := installAlias(); state != aliasAbsent || exists(alias) {
			t.Fatalf("istaryo written beside %s: %v", name, state)
		}
		// An earlier run's istaryo, written before the home's imprint
		// changed hands, leaves.
		os.WriteFile(alias, []byte(ourAlias), 0700)
		if state := installAlias(); state != aliasAbsent || exists(alias) {
			t.Fatalf("this runtime's istaryo kept beside %s: %v", name, state)
		}
		// Whatever else is there stays.
		for _, kept := range []string{"#!/bin/sh\necho mine\n", wslLauncher(p, other, "istaryo", "cli")} {
			os.WriteFile(alias, []byte(kept), 0700)
			if state := installAlias(); state != aliasAbsent {
				t.Fatalf("beside %s: %v", name, state)
			}
			if content, _ := os.ReadFile(alias); string(content) != kept {
				t.Fatalf("changed an istaryo beside %s", name)
			}
		}
	}

	// A home whose imprint the person removed keeps its istaryo.
	os.Remove(command)
	os.WriteFile(alias, []byte(ourAlias), 0700)
	if state := installAlias(); state != aliasAbsent || !exists(alias) {
		t.Fatal("istaryo removed from a home without imprint:", state)
	}
}

// Every update and repair runs Windows setup, which gives each recorded WSL
// home istaryo beside its imprint, also homes registered from the CLI or the
// dashboard, which the installer's saved choices do not replay (ADR 0433).
func TestWindowsSetupGivesRegisteredWSLHomesIstaryoBesideTheirImprint(t *testing.T) {
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	var calls [][]string
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		calls = append(calls, args)
		if args[1] == "Gone" {
			return "", errors.New("distribution unavailable")
		}
		return answerWSL(local, nil)(args...)
	}
	bp := backendPaths{ProjectDir: project, VenvPython: `D:\Custom\python.exe`, DataDir: "/data"}
	ours := wslProfile{Distribution: "Ubuntu", Home: "/home/ours", ClaudeHome: "/home/ours/.claude", CodexHome: "/home/ours/.codex"}
	if _, err := installWSLCommand(ours, bp, local, func(string) error { return nil }); err != nil {
		t.Fatal(err)
	}
	linux := wslProfile{Distribution: "Ubuntu", Home: "/home/linux", CodexHome: "/home/linux/.codex"}
	os.MkdirAll(local("/home/linux/.local/bin"), 0700)
	os.WriteFile(local("/home/linux/.local/bin/imprint"), []byte("#!/bin/sh\nexec linux-imprint\n"), 0700)
	gone := wslProfile{Distribution: "Gone", Home: "/home/gone", CodexHome: "/home/gone/.codex"}
	for _, r := range []wslRegistration{
		// The unreachable distribution comes first: the pass goes on past it.
		{Profile: gone, Target: "codex"},
		{Profile: ours, User: "alex", Target: "claude-code", CustomProfile: true},
		{Profile: ours, User: "alex", Target: "codex", CustomProfile: true},
		{Profile: linux, Target: "codex"},
	} {
		if err := saveWSLRegistration(project, r, false); err != nil {
			t.Fatal(err)
		}
	}

	addWSLAliasCommands(project)
	if content, _ := os.ReadFile(local("/home/ours/.local/bin/istaryo")); string(content) != wslLauncher(ours, bp, "istaryo", "cli") {
		t.Fatalf("istaryo beside this runtime's imprint: %q", content)
	}
	if _, err := os.Lstat(local("/home/linux/.local/bin/istaryo")); !os.IsNotExist(err) {
		t.Fatal("istaryo written beside a Linux installation's imprint")
	}
	var chmods [][]string
	for _, c := range calls {
		if slices.Contains(c, "chmod") {
			chmods = append(chmods, c)
		}
	}
	// One home, as its registration's user, however many clients it has.
	want := wslArgs("Ubuntu", "alex", "chmod", "700", "/home/ours/.local/bin/istaryo")
	if len(chmods) != 1 || !slices.Equal(chmods[0], want) {
		t.Fatalf("made executable as %v", chmods)
	}

	// The next setup finds it in place.
	calls = nil
	addWSLAliasCommands(project)
	if content, _ := os.ReadFile(local("/home/ours/.local/bin/istaryo")); string(content) != wslLauncher(ours, bp, "istaryo", "cli") {
		t.Fatalf("istaryo changed: %q", content)
	}
	if backups, _ := filepath.Glob(local("/home/ours/.local/bin/istaryo.*")); len(backups) != 0 {
		t.Fatal("rewrote an unchanged istaryo:", backups)
	}
}

func TestWSLRegistrationDoesNotOverwriteForeignLauncherOrMalformedConfig(t *testing.T) {
	root := t.TempDir()
	p := wslProfile{Distribution: "Ubuntu", Home: "/fixture", CodexHome: "/fixture/.codex"}
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	os.MkdirAll(local(p.CodexHome), 0700)
	launcher := local(p.CodexHome + "/imprint-wsl")
	os.WriteFile(launcher, []byte("user launcher\n"), 0600)
	bp := backendPaths{ProjectDir: "/runtime", VenvPython: "/python", DataDir: "/data"}
	if err := applyWSLProfile(p, bp, "codex", local, func(string) error { return nil }); err == nil {
		t.Fatal("foreign launcher overwritten")
	}
	after, _ := os.ReadFile(launcher)
	if string(after) != "user launcher\n" {
		t.Fatal("foreign launcher changed")
	}
	os.Remove(launcher)
	config := local(p.CodexHome + "/config.toml")
	original := []byte("[broken\n")
	os.WriteFile(config, original, 0600)
	if err := applyWSLProfile(p, bp, "codex", local, func(string) error { return nil }); err == nil {
		t.Fatal("malformed TOML accepted")
	}
	after, _ = os.ReadFile(config)
	if string(after) != string(original) {
		t.Fatal("malformed config overwritten")
	}
}

// Without Cursor CLI in the distribution, registering Cursor only lets learn
// read its store (ADRs 0052, 0235).
func TestWSLCursorRegistrationWithoutCursorCLIRecordsItsStoreAndWritesNothing(t *testing.T) {
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		return "/home/test\n/home/test/.claude\n\n/home/test/.claude.json\n/home/test/.cursor\n\n\n", nil
	}
	p, err := probeWSL("Ubuntu", "", "", "", "")
	if err != nil || p.CursorHome != "/home/test/.cursor" || p.CodexHome != "" {
		t.Fatalf("profile = %+v, %v", p, err)
	}
	if dir, err := wslClientDir(p, "cursor"); err != nil || dir != p.CursorHome {
		t.Fatalf("cursor store = %q, %v", dir, err)
	}
	if _, err := wslClientDir(p, "vim"); err == nil {
		t.Fatal("an unknown target was accepted")
	}

	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	local := func(value string) string { return filepath.Join(root, "profile", filepath.FromSlash(value)) }
	if err := os.MkdirAll(local(p.CursorHome), 0700); err != nil {
		t.Fatal(err)
	}
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	if err := applyWSLProfile(p, bp, "cursor", local, func(string) error { t.Fatal("nothing to make executable"); return nil }); err != nil {
		t.Fatal(err)
	}
	if entries, _ := os.ReadDir(local(p.CursorHome)); len(entries) != 0 {
		t.Fatalf("registering Cursor wrote %v", entries)
	}
	if err := applyWSLProfile(wslProfile{Distribution: "Ubuntu", Home: "/home/test"}, bp, "cursor", local, nil); err == nil {
		t.Fatal("a profile without Cursor was registered")
	}

	// Disable drops the record and touches nothing else, such as a Linux
	// installation's own entry.
	if err := saveWSLRegistration(project, wslRegistration{Profile: p, Target: "cursor"}, false); err != nil {
		t.Fatal(err)
	}
	linux := `{"mcpServers":{"imprint":{"command":"/home/test/.local/share/imprint/.venv/bin/python"}}}`
	writeCleanupFixture(t, local(path.Join(p.CursorHome, "mcp.json")), linux)
	runWSL = answerWSL(local, nil)
	if err := cleanupWSLRegistrations(project, wslTargets()); err != nil {
		t.Fatal(err)
	}
	if records, _ := readWSLRegistrations(project); len(records) != 0 {
		t.Fatalf("records = %+v", records)
	}
	if _, err := os.Stat(local(p.CursorHome)); err != nil {
		t.Fatal("the Cursor profile was removed")
	}
	if content, _ := os.ReadFile(local(path.Join(p.CursorHome, "mcp.json"))); string(content) != linux {
		t.Fatalf("another runtime's entry changed: %s", content)
	}
}

// Cursor CLI can switch cursor-agent and agent to Grok's agent-host: the
// probe passes over a program that is not Cursor CLI, takes Cursor's own link
// where one is on PATH, else the newest version Cursor's installer keeps, and
// records none without one (ADR 0440).
func TestWSLProbeFindsCursorCLIPastAnotherProgramWithItsNames(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil || runtime.GOOS != "linux" {
		t.Skip("the probe runs in a distribution's Linux shell")
	}
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		at := slices.Index(args, "--exec")
		child := exec.Command(args[at+1], args[at+2:]...)
		child.Env = []string{"PATH=/usr/bin:/bin"}
		out, err := child.Output()
		return string(out), err
	}
	program := func(file, version string) string {
		t.Helper()
		writeCleanupFixture(t, file, "#!/bin/sh\necho '"+version+"'\n")
		if err := os.Chmod(file, 0700); err != nil {
			t.Fatal(err)
		}
		return file
	}
	home := t.TempDir()
	bin := filepath.Join(home, ".local", "bin")
	link := func(target, name string) string {
		t.Helper()
		file := filepath.Join(bin, name)
		os.Remove(file)
		if err := os.MkdirAll(bin, 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(target, file); err != nil {
			t.Fatal(err)
		}
		return file
	}
	recorded := func(want string) {
		t.Helper()
		p, err := probeWSL("Ubuntu", "", home, "", "")
		if err != nil || p.CursorCLI != want {
			t.Fatalf("Cursor CLI recorded as %q (%v), not %q", p.CursorCLI, err, want)
		}
	}
	writeCleanupFixture(t, filepath.Join(home, ".profile"), "echo a greeting\nPATH=\"$HOME/.local/bin:$PATH\"\n")
	grok := program(filepath.Join(home, ".grok", "bin", "agent-host"), "grok 2.0.15 (f5c6f2a85b5a, public 1.0.106) [unified]")
	link(grok, "cursor-agent")
	link(grok, "agent")
	recorded("")

	versions := filepath.Join(home, ".local", "share", "cursor-agent", "versions")
	older := program(filepath.Join(versions, "2026.12.10-bbb5732", "cursor-agent"), "2026.12.10-bbb5732")
	newest := program(filepath.Join(versions, "2026.12.14-b001b4d", "cursor-agent"), "2026.12.14-b001b4d")
	recorded(newest)
	recorded(link(older, "agent"))
	elsewhere := program(filepath.Join(home, "opt", "cursor"), "2026.12.14-b001b4d")
	recorded(link(elsewhere, "cursor-agent"))
}

// Cursor CLI runs inside the distribution: with it on the login shell's
// PATH, registering Cursor writes the bridge launcher, the MCP entry and the
// rule into the profile's ~/.cursor, and imprint disconnect cursor takes out
// only those (ADR 0235).
func TestWSLCursorCLIRegistrationWritesItsMCPEntryRuleAndHooks(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("IMPRINT_INSTRUCTIONS_FULL_RULES", "")
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	local := func(value string) string {
		return filepath.Join(root, "profiles", filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	var probe string
	runWSL = func(args ...string) (string, error) {
		if joined := strings.Join(args, " "); strings.Contains(joined, "imprint-probe") {
			probe = joined
			return "/home/test\n\n\n/home/test/.claude.json\n/home/test/.cursor\n\n\n/home/test/.local/bin/agent\n", nil
		}
		return answerWSL(local, nil)(args...)
	}
	p, err := probeWSL("Ubuntu", "", "", "", "")
	if err != nil || p.CursorCLI != "/home/test/.local/bin/agent" || p.CursorHome != "/home/test/.cursor" {
		t.Fatalf("profile = %+v, %v", p, err)
	}
	// The login shell's PATH, where the Dispatcher looks for clients too (ADRs 0222, 0440).
	if !strings.Contains(probe, `HOME=$home sh -lc "$4"`) || !strings.HasSuffix(probe, cursorLookup) {
		t.Fatalf("probe does not ask the login shell for Cursor CLI: %s", probe)
	}

	registry := local(path.Join(p.CursorHome, "mcp.json"))
	rule := local(path.Join(p.CursorHome, "rules", "imprint", "imprint.mdc"))
	former := local(path.Join(p.CursorHome, "rules", "imprint.mdc")) // before ADR 0446
	userRule := local(path.Join(p.CursorHome, "rules", "mine.mdc"))
	hooksFile := local(path.Join(p.CursorHome, "hooks.json"))
	launcher := path.Join(p.CursorHome, "imprint-wsl")
	writeCleanupFixture(t, registry, `{"mcpServers":{"other":{"command":"keep-other","args":["serve"]}},"keep":true}`)
	writeCleanupFixture(t, userRule, "User rule.\n")
	writeCleanupFixture(t, former, "an earlier release's rule")
	writeCleanupFixture(t, hooksFile, `{"version":1,"hooks":{"stop":[{"command":"./mine.sh"}]}}`)
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, ".venv", "bin", "python"), DataDir: filepath.Join(project, "data")}
	var executable []string
	apply := func() {
		t.Helper()
		if err := applyWSLProfile(p, bp, "cursor", local, func(value string) error { executable = append(executable, value); return nil }); err != nil {
			t.Fatal(err)
		}
	}
	files := func() []string {
		var contents []string
		for _, file := range []string{registry, rule, local(launcher), hooksFile} {
			content, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			contents = append(contents, string(content))
		}
		return contents
	}
	apply()
	first := files()
	apply()
	if again := files(); !slices.Equal(first, again) {
		t.Fatalf("re-running changed the profile:\n%q\n%q", first, again)
	}
	data, err := jsonutil.ReadJSON(registry)
	if err != nil {
		t.Fatal(err)
	}
	servers := data["mcpServers"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	if entry["command"] != launcher || !slices.Equal(entry["args"].([]any), []any{"mcp"}) || servers["other"] == nil || data["keep"] != true {
		t.Fatalf("mcp.json = %v", data)
	}
	// It forwards the session's workspace pin and run marker as the native entry does (ADR 0264).
	if env, _ := json.Marshal(entry["env"]); string(env) != `{"IMPRINT_DISPATCH_RUN":"${env:IMPRINT_DISPATCH_RUN}","IMPRINT_WORKSPACE":"${env:IMPRINT_WORKSPACE}"}` {
		t.Fatalf("mcp.json env = %s", env)
	}
	if !strings.HasPrefix(first[2], "#!/bin/sh\n"+wslBridgeMarker+" (imprint-wsl).\n") || !strings.Contains(first[2], shellQuote(wslBridge(project))) {
		t.Fatalf("launcher = %s", first[2])
	}
	// Cursor loads skills, so it gets the short block unless full_rules lists it (ADR 0214).
	if first[1] != instructions.Rule("cursor", false) {
		t.Fatalf("rule = %q", first[1])
	}
	if _, err := os.Stat(former); !os.IsNotExist(err) {
		t.Fatal("the rule's former copy remains, so Cursor would load it twice")
	}
	if kept, _ := filepath.Glob(former + ".imprint-*.bak"); len(kept) != 1 || readFile(t, kept[0]) != "an earlier release's rule" {
		t.Fatalf("a former copy that is not this release's text was not kept: %v", kept)
	}
	if prompt := path.Join(path.Dir(launcher), wslPromptName); !slices.Equal(executable, []string{launcher, prompt, launcher, prompt}) {
		t.Fatalf("made executable: %v", executable)
	}
	// Cursor's hooks, in its own format, through the launcher (ADR 0236).
	hooksData, err := jsonutil.ReadJSON(hooksFile)
	if err != nil {
		t.Fatal(err)
	}
	command := func(action string) string { return shellQuote(launcher) + " hook " + action }
	want := map[string][]map[string]any{
		"sessionStart": {{"command": command("session-start")}},
		"preCompact":   {{"command": command("pre-compact")}},
		"postToolUse":  {{"command": command("post-search"), "matcher": "MCP:search"}, {"command": command("cursor-post-read"), "matcher": "Read|Grep"}},
		"stop":         {{"command": "./mine.sh"}, {"command": command("stop")}},
		"sessionEnd":   {{"command": command("stop")}},
		// Cursor's prompt waits for these, bounded by their timeout (ADR 0277).
		"beforeShellExecution": {{"command": command("cursor-approval"), "timeout": hooks.CursorApprovalTimeout}},
		"beforeMCPExecution":   {{"command": command("cursor-approval"), "timeout": hooks.CursorApprovalTimeout}},
	}
	// The notice hooks run the script beside the launcher (ADR 0475).
	notices := func(event string) string {
		return shellQuote(path.Join(path.Dir(launcher), wslPromptName)) + " " + event
	}
	want["postToolUse"] = append(want["postToolUse"], map[string]any{"command": notices("PostToolUse"), "timeout": 5})
	want["preToolUse"] = []map[string]any{{"command": notices("PreToolUse"), "matcher": "^MCP:", "timeout": 5}}
	gotHooks, _ := json.Marshal(hooksData["hooks"])
	wantHooks, _ := json.Marshal(want)
	if string(gotHooks) != string(wantHooks) || hooksData["version"] != float64(1) {
		t.Fatalf("hooks.json = %s, want %s", gotHooks, wantHooks)
	}

	// imprint disconnect cursor removes the recorded registration's files.
	if err := saveWSLRegistration(project, wslRegistration{Profile: p, Target: "cursor"}, false); err != nil {
		t.Fatal(err)
	}
	cursor, _ := selectClients("cursor")
	if err := disconnectClients(cursor, project); err != nil {
		t.Fatal(err)
	}
	data, err = jsonutil.ReadJSON(registry)
	if err != nil {
		t.Fatal(err)
	}
	if servers := data["mcpServers"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil || data["keep"] != true {
		t.Fatalf("removal left %v", data)
	}
	for _, gone := range []string{rule, local(launcher), local(path.Join(path.Dir(launcher), wslPromptName))} {
		if _, err := os.Stat(gone); !os.IsNotExist(err) {
			t.Fatalf("%s remains", gone)
		}
	}
	if content, _ := os.ReadFile(userRule); string(content) != "User rule.\n" {
		t.Fatal("removal touched the user's rule")
	}
	hooksData, err = jsonutil.ReadJSON(hooksFile)
	if err != nil {
		t.Fatal(err)
	}
	if left, _ := json.Marshal(hooksData["hooks"]); string(left) != `{"stop":[{"command":"./mine.sh"}]}` {
		t.Fatalf("removal left hooks %s", left)
	}
	if records, _ := readWSLRegistrations(project); len(records) != 0 {
		t.Fatalf("records = %+v", records)
	}
}

// Cline runs inside WSL: its probed directory gets the bridge launcher, the
// MCP entry in its data directory and the rule in its rules directory, and
// no hooks (ADR 0056).
func TestWSLClineRegistrationWritesItsSettingsAndRule(t *testing.T) {
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	var probe []string
	runWSL = func(args ...string) (string, error) {
		probe = args
		return "/home/test\n\n\n/home/test/.claude.json\n\n/home/test/cline dir\n\n", nil
	}
	p, err := probeWSL("Ubuntu", "", "", "", "")
	if err != nil || p.ClineHome != "/home/test/cline dir" || p.ClaudeHome != "" {
		t.Fatalf("profile = %+v, %v", p, err)
	}
	if script := strings.Join(probe, " "); !strings.Contains(script, `cline=${CLINE_DIR:-$home/.cline}`) {
		t.Fatalf("probe does not honor CLINE_DIR: %s", script)
	}

	root := t.TempDir()
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	settings := local(path.Join(p.ClineHome, "data", "settings", "cline_mcp_settings.json"))
	rule := local(path.Join(p.ClineHome, "rules", "imprint.md"))
	launcher := path.Join(p.ClineHome, "imprint-wsl")
	writeCleanupFixture(t, settings, `{"mcpServers":{"other":{"command":"keep-other"},`+
		`"imprint":{"transport":{"type":"stdio","command":"/stale/imprint"},"disabled":true,"timeout":90}},"keep":true}`)
	writeCleanupFixture(t, local(path.Join(p.ClineHome, "rules", "mine.md")), "User rule.\n")
	bp := backendPaths{ProjectDir: `C:\Imprint`, VenvPython: `C:\Imprint\.venv\Scripts\python.exe`, DataDir: `C:\Imprint\data`}
	var executable []string
	apply := func() {
		t.Helper()
		if err := applyWSLProfile(p, bp, "cline", local, func(value string) error { executable = append(executable, value); return nil }); err != nil {
			t.Fatal(err)
		}
	}
	apply()
	first, _ := os.ReadFile(settings)
	apply()
	second, _ := os.ReadFile(settings)
	if string(first) != string(second) {
		t.Fatal("registration is not idempotent")
	}
	data, err := jsonutil.ReadJSON(settings)
	if err != nil {
		t.Fatal(err)
	}
	servers := data["mcpServers"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	if entry["command"] != launcher || entry["transport"] != nil || entry["disabled"] != true || entry["timeout"] != float64(90) {
		t.Fatalf("imprint entry = %v", entry)
	}
	if servers["other"] == nil || data["keep"] != true {
		t.Fatalf("lost unrelated settings: %v", data)
	}
	if content, _ := os.ReadFile(rule); string(content) != instructions.ClineRule {
		t.Fatalf("rule = %q", content)
	}
	if len(executable) != 2 || executable[0] != launcher {
		t.Fatalf("launcher made executable as %v", executable)
	}
	if entries, _ := os.ReadDir(local(p.ClineHome)); len(entries) != 3 { // data, rules, imprint-wsl
		t.Fatalf("Cline profile holds %v", entries)
	}

	if err := removeWSLProfile(p, "cline", local); err != nil {
		t.Fatal(err)
	}
	data, _ = jsonutil.ReadJSON(settings)
	if servers := data["mcpServers"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil {
		t.Fatalf("removal left %v", servers)
	}
	for _, gone := range []string{rule, local(launcher)} {
		if _, err := os.Stat(gone); !os.IsNotExist(err) {
			t.Fatalf("%s remains", gone)
		}
	}
	if content, _ := os.ReadFile(local(path.Join(p.ClineHome, "rules", "mine.md"))); string(content) != "User rule.\n" {
		t.Fatal("removal touched the user's rule")
	}

	// An entry that now points elsewhere belongs to another runtime.
	apply()
	writeCleanupFixture(t, settings, `{"mcpServers":{"imprint":{"command":"/other/runtime"}}}`)
	if err := removeWSLProfile(p, "cline", local); err == nil {
		t.Fatal("removed another runtime's entry")
	}
}

// Copilot runs inside WSL: its probed home gets the bridge launcher, the MCP
// entry, the managed instructions block and Imprint's hooks file, whose
// commands call the launcher (ADR 0057).
func TestWSLCopilotRegistrationWritesItsHome(t *testing.T) {
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	var probe []string
	runWSL = func(args ...string) (string, error) {
		probe = args
		return "/home/test\n\n\n/home/test/.claude.json\n\n\n/home/test/copilot's home\n", nil
	}
	p, err := probeWSL("Ubuntu", "", "", "", "")
	if err != nil || p.CopilotHome != "/home/test/copilot's home" {
		t.Fatalf("profile = %+v, %v", p, err)
	}
	if script := strings.Join(probe, " "); !strings.Contains(script, `copilot=${COPILOT_HOME:-$home/.copilot}`) {
		t.Fatalf("probe does not honor COPILOT_HOME: %s", script)
	}

	root := t.TempDir()
	local := func(value string) string {
		return filepath.Join(root, filepath.FromSlash(strings.TrimPrefix(value, "/")))
	}
	registry := local(path.Join(p.CopilotHome, "mcp-config.json"))
	rules := local(path.Join(p.CopilotHome, "copilot-instructions.md"))
	hooksFile := local(path.Join(p.CopilotHome, "hooks", "imprint.json"))
	launcher := path.Join(p.CopilotHome, "imprint-wsl")
	writeCleanupFixture(t, registry, `{"mcpServers":{"other":{"type":"stdio","command":"keep-other","tools":["*"]}}}`)
	writeCleanupFixture(t, rules, "User guidance.\n")
	bp := backendPaths{ProjectDir: `C:\Imprint`, VenvPython: `C:\Imprint\.venv\Scripts\python.exe`, DataDir: `C:\Imprint\data`}
	apply := func() {
		t.Helper()
		if err := applyWSLProfile(p, bp, "copilot", local, func(string) error { return nil }); err != nil {
			t.Fatal(err)
		}
	}
	apply()
	first, _ := os.ReadFile(hooksFile)
	apply()
	second, _ := os.ReadFile(hooksFile)
	if string(first) != string(second) {
		t.Fatal("registration is not idempotent")
	}
	data, err := jsonutil.ReadJSON(registry)
	if err != nil {
		t.Fatal(err)
	}
	entry := data["mcpServers"].(map[string]any)["imprint"].(map[string]any)
	if entry["command"] != launcher || entry["type"] != "stdio" || len(entry["tools"].([]any)) != 1 || data["mcpServers"].(map[string]any)["other"] == nil {
		t.Fatalf("mcp-config.json = %v", data)
	}
	if content, _ := os.ReadFile(rules); !strings.HasPrefix(string(content), "User guidance.\n") || !strings.Contains(string(content), instructions.MarkerStart) {
		t.Fatalf("instructions = %q", content)
	}
	if string(second) != string(copilotHooks(shellQuote(launcher)+" hook copilot-session-start", shellQuote(launcher)+" hook stop")) {
		t.Fatalf("hooks = %s", second)
	}

	if err := removeWSLProfile(p, "copilot", local); err != nil {
		t.Fatal(err)
	}
	data, _ = jsonutil.ReadJSON(registry)
	if servers := data["mcpServers"].(map[string]any); servers["imprint"] != nil || servers["other"] == nil {
		t.Fatalf("removal left %v", servers)
	}
	if content, _ := os.ReadFile(rules); !strings.HasPrefix(string(content), "User guidance.\n") || strings.Contains(string(content), instructions.MarkerStart) {
		t.Fatalf("instructions after removal = %q", content)
	}
	for _, gone := range []string{hooksFile, local(launcher)} {
		if _, err := os.Stat(gone); !os.IsNotExist(err) {
			t.Fatalf("%s remains", gone)
		}
	}
}

// The listing names every WSL target from the clients table, each
// distribution's profiles, and which of them this installation enrolled.
func TestWSLListingReportsProfilesAndEnrollment(t *testing.T) {
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		if strings.Join(args, " ") == "--list --quiet" {
			return "Ubuntu\r\nDebian\r\nrancher-desktop\r\n", nil
		}
		if args[1] == "Debian" {
			return "", errors.New("distribution unavailable")
		}
		return "/home/me\n/home/me/.claude\n\n/home/me/.claude.json\n/home/me/.cursor\n/home/me/.cline\n\n\n" +
			"/home/me/.grok\n/home/me/.config/opencode\n/home/me/.local/share/opencode\n", nil
	}
	project := t.TempDir()
	ubuntu := wslProfile{Distribution: "Ubuntu", Home: "/home/me", ClaudeHome: "/home/me/.claude", CursorHome: "/home/me/.cursor"}
	for _, r := range []wslRegistration{
		{Profile: ubuntu, Target: "claude-code"},
		{Profile: ubuntu, Target: "codex", User: "someone-else"},
	} {
		if err := saveWSLRegistration(project, r, false); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(project, ".wsl-integrations.txt"), []byte("Ubuntu|cursor\n"), 0600); err != nil {
		t.Fatal(err)
	}

	listing := listWSL(project)
	encoded, _ := json.Marshal(listing)
	want := `{"targets":[{"name":"claude-code","label":"Claude Code"},{"name":"cursor","label":"Cursor"},{"name":"codex","label":"Codex"},{"name":"copilot","label":"GitHub Copilot"},{"name":"cline","label":"Cline"},{"name":"opencode","label":"OpenCode"},{"name":"grok","label":"Grok"}],` +
		`"distributions":[{"distribution":"Ubuntu","home":"/home/me","clients":[` +
		`{"name":"claude-code","profile":"/home/me/.claude","enrolled":true},` +
		`{"name":"cursor","profile":"/home/me/.cursor","enrolled":true},` +
		`{"name":"codex","profile":"","enrolled":false},` +
		`{"name":"copilot","profile":"","enrolled":false},` +
		`{"name":"cline","profile":"/home/me/.cline","enrolled":false},` +
		`{"name":"opencode","profile":"/home/me/.config/opencode","enrolled":false},` +
		`{"name":"grok","profile":"/home/me/.grok","enrolled":false}]},` +
		`{"distribution":"Debian","error":"distribution unavailable","clients":[` +
		`{"name":"claude-code","profile":"","enrolled":false},{"name":"cursor","profile":"","enrolled":false},{"name":"codex","profile":"","enrolled":false},` +
		`{"name":"copilot","profile":"","enrolled":false},{"name":"cline","profile":"","enrolled":false},` +
		`{"name":"opencode","profile":"","enrolled":false},{"name":"grok","profile":"","enrolled":false}]}]}`
	if string(encoded) != want {
		t.Fatalf("listing\n got %s\nwant %s", encoded, want)
	}

	runWSL = func(...string) (string, error) { return "", errors.New("WSL is not installed") }
	if listing := listWSL(project); listing.Error != "WSL discovery unavailable: WSL is not installed" || len(listing.Distributions) != 0 {
		t.Fatalf("unavailable WSL: %+v", listing)
	}
}
