package cmd

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/hooks"
)

// Claude Code gets the prompt hook where a shell runs it: everywhere but a
// Windows without Git Bash, where Claude Code falls back to PowerShell
// (ADR 0212).
func TestClaudeCodeHooksIncludePromptNoticesWhereAShellRunsThem(t *testing.T) {
	hp := hooks.Paths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/.venv/bin/python", DataDir: "/opt/imprint/data"}
	find := func(specs []hookSpec) *hookSpec {
		for i := range specs {
			if specs[i].event == "UserPromptSubmit" {
				return &specs[i]
			}
		}
		return nil
	}
	got := find(claudeCodeHooks(hp, true))
	if got == nil || got.command != hooks.PromptNoticesCommand(hp) || got.async || got.timeout != 5 {
		t.Fatalf("prompt hook: %+v", got)
	}
	if find(claudeCodeHooks(hp, false)) != nil {
		t.Fatal("a prompt hook without a shell to run it")
	}
}

func TestSetupHooksOwnsThePromptHookAcrossRelocationAndWithdrawal(t *testing.T) {
	settings := filepath.Join(t.TempDir(), "settings.json")
	if err := os.WriteFile(settings, []byte(`{"hooks":{"UserPromptSubmit":[{"hooks":[{"type":"command","command":"my-own-hook"}]}]}}`), 0600); err != nil {
		t.Fatal(err)
	}
	read := func() string {
		data, err := os.ReadFile(settings)
		if err != nil {
			t.Fatal(err)
		}
		var decoded map[string]any
		if err := json.Unmarshal(data, &decoded); err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	writeClaudeCodeHooks(settings, backendPaths{ProjectDir: "/old place", VenvPython: "/old place/python", DataDir: "/data"}, true)
	writeClaudeCodeHooks(settings, backendPaths{ProjectDir: "/new place", VenvPython: "/new place/python", DataDir: "/data"}, true)
	content := read()
	// One notice hook on each prompt, one after each tool call and one after each that failed (ADRs 0212, 0240, 0475).
	if strings.Count(content, ". '/new place/imprint/prompt_notices.sh'") != 3 && strings.Count(content, `. \"/new place/imprint/prompt_notices.sh\"`) != 3 ||
		strings.Contains(content, "/old place") ||
		strings.Count(content, "IMPRINT_NOTICE_EVENT=PostToolUse ") != 1 || strings.Count(content, "IMPRINT_NOTICE_EVENT=PostToolUseFailure ") != 1 || !strings.Contains(content, "my-own-hook") {
		t.Fatalf("relocated notice hooks: %s", content)
	}
	writeClaudeCodeHooks(settings, backendPaths{ProjectDir: "/new place", VenvPython: "/new place/python", DataDir: "/data"}, false)
	content = read()
	if strings.Contains(content, "prompt_notices.sh") || !strings.Contains(content, "my-own-hook") {
		t.Fatalf("withdrawn prompt hook: %s", content)
	}
}

// Codex gets the notice hooks, after each tool call and on each prompt, on
// every platform: on Windows as calls of Istaryo's server (ADRs 0275, 0475).
func TestCodexHooksIncludeNotices(t *testing.T) {
	hp := hooks.Paths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/.venv/bin/python", DataDir: "/opt/imprint/data"}
	found := map[string]hookSpec{}
	for _, spec := range codexHooks(hp) {
		found[spec.event] = spec
	}
	if found["SessionStart"].matcher != "startup|resume" || !found["Stop"].async {
		t.Fatalf("lifecycle hooks: %+v", found)
	}
	tool, prompt := found["PostToolUse"], found["UserPromptSubmit"]
	if windows := runtime.GOOS == "windows"; windows != (tool.command == "") || windows != (prompt.command == "") ||
		windows != strings.HasPrefix(found["SessionStart"].command, "& '") || windows != strings.HasPrefix(found["Stop"].command, "& '") {
		t.Fatalf("hooks PowerShell cannot run, or would be started for: %+v", found)
	}
	if tool.command != hooks.CodexNoticesCommand(hp, "PostToolUse") || tool.matcher != "" || tool.async || tool.timeout != 5 ||
		prompt.command != hooks.CodexNoticesCommand(hp, "UserPromptSubmit") || prompt.async || prompt.timeout != 5 {
		t.Fatalf("notice hooks: %+v", found)
	}
}

func TestWriteCodexHooksOwnsTheNoticeHooksAcrossRelocation(t *testing.T) {
	path := filepath.Join(t.TempDir(), "hooks.json")
	if err := os.WriteFile(path, []byte(`{"hooks":{"PostToolUse":[{"hooks":[{"type":"command","command":"my-own-hook"}]}],`+
		`"UserPromptSubmit":[{"hooks":[{"type":"command","command":"sh '/gone/imprint/prompt_notices.sh' '/data' UserPromptSubmit"}]}]}}`), 0600); err != nil {
		t.Fatal(err)
	}
	current := func() bool { return true }
	writeCodexHooks(path, hooks.Paths{ProjectDir: "/old place", VenvPython: "/old place/python", DataDir: "/data"}, current)
	writeCodexHooks(path, hooks.Paths{ProjectDir: "/new place", VenvPython: "/new place/python", DataDir: "/data"}, current)
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	content := string(data)
	if !strings.Contains(content, "my-own-hook") || strings.Contains(content, "/old place") || strings.Contains(content, "/gone/") {
		t.Fatalf("hooks: %s", content)
	}
	notices := []string{"' PostToolUse\"", "' UserPromptSubmit\""}
	if runtime.GOOS == "windows" {
		notices = []string{`"event": "PostToolUse"`, `"event": "UserPromptSubmit"`}
	}
	if strings.Count(content, "\"PostToolUse\":") != 1 || strings.Count(content, notices[0]) != 1 || strings.Count(content, notices[1]) != 1 {
		t.Fatalf("notice hooks: %s", content)
	}
}

// A Codex before 0.148.0 refuses a whole hooks file that holds a call of an
// MCP server, the person's own hooks included: such a Codex gets none, and
// loses the ones an earlier setup wrote for a newer one (ADR 0475).
func TestAnOlderCodexFindsNoServerCallInItsHooksFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "hooks.json")
	if err := os.WriteFile(path, []byte(`{"hooks":{"PostToolUse":[{"hooks":[{"type":"command","command":"my-own-hook"}]}]}}`), 0600); err != nil {
		t.Fatal(err)
	}
	asked := 0
	write := func(current bool) string {
		t.Helper()
		for _, event := range []string{"PostToolUse", "UserPromptSubmit"} {
			set, err := setCodexHook(path, hookSpec{event, "", "", 5, false}, func() bool { asked++; return current })
			if err != nil || set != current {
				t.Fatalf("%s: set %v, %v", event, set, err)
			}
		}
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	if content := write(true); strings.Count(content, `"mcp_tool"`) != 2 || !strings.Contains(content, "my-own-hook") {
		t.Fatalf("a current Codex: %s", content)
	}
	if content := write(false); strings.Contains(content, "mcp_tool") || !strings.Contains(content, "my-own-hook") {
		t.Fatalf("an older Codex: %s", content)
	}
	if set, err := setCodexHook(path, hookSpec{"Stop", "", "a command", 5, false}, func() bool { asked = -1; return false }); !set || err != nil || asked < 0 {
		t.Fatalf("a command hook needs no version: %v %v", set, err)
	}
}

// Codex's approval requests in a terminal reach the dashboard through its
// PermissionRequest hook on every platform, given five seconds beyond the
// hook's own wait, and a second setup changes nothing (ADR 0515).
func TestCodexHooksOfferApprovalRequestsToTheDashboard(t *testing.T) {
	hp := hooks.Paths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/.venv/bin/python", DataDir: "/opt/imprint/data"}
	var found []hookSpec
	for _, spec := range codexHooks(hp) {
		if spec.event == "PermissionRequest" {
			found = append(found, spec)
		}
	}
	if len(found) != 1 || found[0].command != hooks.CodexPermissionRequestCommand(hp) || found[0].matcher != "" ||
		found[0].async || found[0].timeout != hooks.CodexPermissionRequestTimeout {
		t.Fatalf("PermissionRequest hooks %+v", found)
	}
	// Codex runs it in PowerShell on Windows, which needs the call operator for a quoted path.
	if !strings.HasSuffix(found[0].command, " codex-permission-request '/opt/imprint/data'") ||
		(runtime.GOOS == "windows") != strings.HasPrefix(found[0].command, "& '") {
		t.Fatalf("command: %s", found[0].command)
	}
	path := filepath.Join(t.TempDir(), "hooks.json")
	if err := os.WriteFile(path, []byte(`{"hooks":{"PermissionRequest":[{"hooks":[{"type":"command","command":"my-own-approver"}]}]}}`), 0600); err != nil {
		t.Fatal(err)
	}
	current := func() bool { return true }
	writeCodexHooks(path, hp, current)
	first, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	writeCodexHooks(path, hp, current)
	second, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(first) != string(second) {
		t.Fatalf("a second setup changed the hooks:\n%s\n%s", first, second)
	}
	content := string(second)
	if strings.Count(content, "codex-permission-request") != 1 || strings.Count(content, `"PermissionRequest"`) != 1 ||
		!strings.Contains(content, "my-own-approver") || !strings.Contains(content, fmt.Sprintf(`"timeout": %d`, hooks.CodexPermissionRequestTimeout)) {
		t.Fatalf("hooks: %s", content)
	}
}

// Claude Code's permission prompts and questions reach the dashboard through
// a PermissionRequest hook on every platform, with or without a shell, given
// a minute beyond its own wait (ADR 0249).
func TestClaudeCodeHooksOfferPermissionPromptsToTheDashboard(t *testing.T) {
	hp := hooks.Paths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/.venv/bin/python", DataDir: "/opt/imprint/data"}
	for _, shell := range []bool{true, false} {
		var found []hookSpec
		for _, spec := range claudeCodeHooks(hp, shell) {
			if spec.event == "PermissionRequest" {
				found = append(found, spec)
			}
		}
		if len(found) != 1 || found[0].command != hooks.PermissionRequestCommand(hp) || found[0].matcher != "" ||
			found[0].async || found[0].timeout != hooks.PermissionRequestTimeout {
			t.Fatalf("shell=%v: PermissionRequest hooks %+v", shell, found)
		}
	}
	// The data folder is quoted as every hook command quotes it: single quotes, double quotes on Windows.
	want := " permission-request '/opt/imprint/data'"
	if runtime.GOOS == "windows" {
		want = ` permission-request "/opt/imprint/data"`
	}
	if !strings.HasSuffix(hooks.PermissionRequestCommand(hp), want) {
		t.Fatalf("command: %s", hooks.PermissionRequestCommand(hp))
	}
	settings := filepath.Join(t.TempDir(), "settings.json")
	writeClaudeCodeHooks(settings, backendPaths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/python", DataDir: "/data"}, true)
	writeClaudeCodeHooks(settings, backendPaths{ProjectDir: "/opt/imprint", VenvPython: "/opt/imprint/python", DataDir: "/data"}, true)
	data, err := os.ReadFile(settings)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Count(string(data), "permission-request") != 1 || !strings.Contains(string(data), `"PermissionRequest"`) {
		t.Fatalf("settings: %s", data)
	}
}
