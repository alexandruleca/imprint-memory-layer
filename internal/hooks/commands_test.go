package hooks

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

// installHookFixture copies Imprint's Python modules into an install whose
// path has spaces and an apostrophe. The hooks run them with a bare
// interpreter: hook_entry and the modules it imports are stdlib-only.
func installHookFixture(t *testing.T) string {
	t.Helper()
	root := filepath.Join(t.TempDir(), "Imprint's install with spaces")
	if err := os.MkdirAll(filepath.Join(root, "imprint"), 0755); err != nil {
		t.Fatal(err)
	}
	modules, err := filepath.Glob(filepath.Join("..", "..", "imprint", "*.py"))
	if err != nil || len(modules) == 0 {
		t.Fatalf("no Imprint modules: %v", err)
	}
	for _, module := range modules {
		source, err := os.ReadFile(module)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "imprint", filepath.Base(module)), source, 0644); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

func TestHookCommandsExecuteWithSpacesAndApostrophes(t *testing.T) {
	python := "python3"
	if runtime.GOOS == "windows" {
		python = "python"
	}
	interpreter, err := exec.LookPath(python)
	if err != nil {
		t.Skip("Python needed for hook execution fixture")
	}
	root := installHookFixture(t)
	bp := Paths{ProjectDir: root, VenvPython: interpreter, DataDir: filepath.Join(root, "user's data")}
	run := func(command string) error {
		child := hookShellCommand(command)
		child.Stdin = bytes.NewBufferString(`{"session_id":"fixture"}`)
		output, err := child.CombinedOutput()
		if err != nil {
			t.Logf("%s: %s", command, output)
		}
		return err
	}
	// A read before searching is reminded, never refused (ADR 0142).
	for _, command := range []string{PreReadGateCommand(bp), PostSearchSentinelCommand(bp), PreReadGateCommand(bp)} {
		if err := run(command); err != nil {
			t.Fatal(err)
		}
	}
}

// Copilot runs a command hook in PowerShell on Windows and bash elsewhere,
// and reads a SessionStart hook's context from top-level additionalContext.
func TestCopilotHookCommandsExecuteInCopilotsShell(t *testing.T) {
	python := "python3"
	if runtime.GOOS == "windows" {
		python = "python"
	}
	interpreter, err := exec.LookPath(python)
	if err != nil {
		t.Skip("Python needed for hook execution fixture")
	}
	root := installHookFixture(t)
	bp := Paths{ProjectDir: root, VenvPython: interpreter, DataDir: filepath.Join(root, "user's data")}
	run := func(command, payload string) []byte {
		t.Helper()
		child := copilotShellCommand(command)
		child.Stdin = bytes.NewBufferString(payload)
		output, err := child.Output()
		if err != nil {
			t.Fatalf("%s: %v %s", command, err, output)
		}
		return output
	}
	var start map[string]any
	if err := json.Unmarshal(run(CopilotSessionStartCommand(bp), `{"hook_event_name":"SessionStart","session_id":"s","cwd":"/w","source":"startup"}`), &start); err != nil {
		t.Fatal(err)
	}
	if context, _ := start["additionalContext"].(string); context == "" || start["hookSpecificOutput"] != nil {
		t.Fatalf("SessionStart output %v", start)
	}
	var stop map[string]any
	if err := json.Unmarshal(run(CopilotStopCommand(bp), `{"hook_event_name":"Stop","session_id":"s","stop_reason":"end_turn","stop_hook_active":false}`), &stop); err != nil || len(stop) != 0 {
		t.Fatalf("Stop output %v, %v", stop, err)
	}
}

// Cursor pipes the payload into a hook inside a PowerShell script block on
// Windows, a UTF-8 BOM first, and runs it in sh elsewhere (ADR 0236). Outside
// Windows its commands are Claude Code's, byte for byte, so Cursor drops the
// copies of Claude Code's hooks it would otherwise run as well.
func TestCursorHookCommandsExecuteInCursorsShell(t *testing.T) {
	python := "python3"
	if runtime.GOOS == "windows" {
		python = "python"
	}
	interpreter, err := exec.LookPath(python)
	if err != nil {
		t.Skip("Python needed for hook execution fixture")
	}
	root := installHookFixture(t)
	bp := Paths{ProjectDir: root, VenvPython: interpreter, DataDir: filepath.Join(root, "user's data")}
	if runtime.GOOS != "windows" {
		for cursor, claude := range map[string]string{CursorSessionStartCommand(bp): SessionStartCommand(bp),
			CursorPreCompactCommand(bp): PreCompactCommand(bp), CursorPostSearchCommand(bp): PostSearchSentinelCommand(bp),
			CursorStopCommand(bp): StopCommand(bp)} {
			if cursor != claude {
				t.Errorf("Cursor's %q differs from Claude Code's %q", cursor, claude)
			}
		}
	}
	var stderr bytes.Buffer
	run := func(command, payload string) map[string]any {
		t.Helper()
		child := cursorShellCommand(t, command, payload)
		stderr.Reset()
		child.Stderr = &stderr
		output, err := child.Output()
		if err != nil {
			t.Fatalf("%s: %v %s %s", command, err, output, stderr.Bytes())
		}
		var answer map[string]any
		if len(bytes.TrimSpace(output)) > 0 && json.Unmarshal(output, &answer) != nil {
			t.Fatalf("%s printed %q", command, output)
		}
		return answer
	}
	// What the hook was given, for a failure's message.
	received := func(payload string) string {
		probe := quote(interpreter)
		if runtime.GOOS == "windows" {
			probe = "& '" + strings.ReplaceAll(interpreter, "'", "''") + "'"
		}
		child := cursorShellCommand(t, probe+` -c "import sys;data=sys.stdin.buffer.read();print(len(data),repr(data[:64]))"`, payload)
		output, err := child.CombinedOutput()
		return fmt.Sprintf("%s %v; the shell said %q", bytes.TrimSpace(output), err, stderr.String())
	}
	cursor := `"session_id":"c1","conversation_id":"c1","cursor_version":"2026.11.22","workspace_roots":[]`
	start := run(CursorSessionStartCommand(bp), `{"hook_event_name":"sessionStart","generation_id":"c1",`+cursor+`}`)
	if output, _ := start["hookSpecificOutput"].(map[string]any); output == nil || output["additionalContext"] == "" {
		t.Fatalf("sessionStart answered %v", start)
	}
	compactPayload := `{"hook_event_name":"preCompact","generation_id":"g1",` + cursor + `}`
	if compact := run(CursorPreCompactCommand(bp), compactPayload); compact["user_message"] == nil {
		t.Fatalf("preCompact answered %v; the hook got %s", compact, received(compactPayload))
	}
	read := `{"hook_event_name":"postToolUse","generation_id":"g1","tool_name":"Read",` + cursor + `}`
	if reminded := run(CursorPostReadCommand(bp), read); reminded["additional_context"] == nil {
		t.Fatalf("a read before searching answered %v", reminded)
	}
	run(CursorPostSearchCommand(bp), `{"hook_event_name":"postToolUse","generation_id":"g1","tool_name":"MCP:search",`+cursor+`}`)
	if stop := run(CursorStopCommand(bp), `{"hook_event_name":"stop","generation_id":"g2","status":"completed","transcript_path":null,`+cursor+`}`); len(stop) != 0 {
		t.Fatalf("stop answered %v", stop)
	}
}

// Claude Code's prompt hook is a shell script, not Python (ADR 0212): it
// prints what the conversation's Imprint server prepared, once, in an
// install whose path has spaces and an apostrophe.
func TestPromptNoticesCommandPrintsOnce(t *testing.T) {
	shell := exec.Command("sh", "-c")
	if runtime.GOOS == "windows" {
		// Claude Code runs hooks in Git Bash on Windows, not cmd.exe.
		bash := filepath.Join(os.Getenv("ProgramFiles"), "Git", "bin", "bash.exe")
		if _, err := os.Stat(bash); err != nil {
			t.Skip("Git Bash needed")
		}
		shell = exec.Command(bash, "-c")
	} else if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("sh needed")
	}
	root := filepath.Join(t.TempDir(), "Imprint's install with spaces")
	if err := os.MkdirAll(filepath.Join(root, "imprint"), 0755); err != nil {
		t.Fatal(err)
	}
	script, err := os.ReadFile(filepath.Join("..", "..", "imprint", "prompt_notices.sh"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "imprint", "prompt_notices.sh"), script, 0644); err != nil {
		t.Fatal(err)
	}
	bp := Paths{ProjectDir: root, VenvPython: "unused", DataDir: filepath.Join(root, "user's data")}
	notices := filepath.Join(bp.DataDir, "prompt-notices")
	if err := os.MkdirAll(notices, 0755); err != nil {
		t.Fatal(err)
	}
	// The server writes the text as one JSON string; the hook answers as the event it was registered for (ADR 0240).
	for _, hook := range []struct{ event, command string }{
		{"UserPromptSubmit", PromptNoticesCommand(bp)}, {"PostToolUse", ToolNoticesCommand(bp, "PostToolUse")},
		{"PostToolUseFailure", ToolNoticesCommand(bp, "PostToolUseFailure")},
	} {
		if err := os.WriteFile(filepath.Join(notices, "conversation-1.notice"), []byte(`"New comment"`), 0644); err != nil {
			t.Fatal(err)
		}
		run := func() string {
			child := exec.Command(shell.Path, append(shell.Args[1:], hook.command)...)
			child.Stdin = bytes.NewBufferString(`{"session_id":"conversation-1","hook_event_name":"` + hook.event + `","prompt":"hi"}`)
			output, err := child.CombinedOutput()
			if err != nil {
				t.Fatalf("%s: %v", output, err)
			}
			return string(output)
		}
		want := `{"hookSpecificOutput":{"hookEventName":"` + hook.event + `","additionalContext":"New comment"}}` + "\n"
		got := run()
		if got != want {
			t.Fatalf("%s, first: %q", hook.event, got)
		}
		var decoded map[string]any
		if json.Unmarshal([]byte(got), &decoded) != nil {
			t.Fatalf("%s printed no JSON: %q", hook.event, got)
		}
		if again := run(); again != "" {
			t.Fatalf("%s, second: %q", hook.event, again)
		}
		if by, err := os.ReadFile(filepath.Join(notices, "conversation-1.notice-by")); err != nil || string(by) != hook.event {
			t.Fatalf("%s left %q (%v) for the server", hook.event, by, err)
		}
	}
}

// A shell that cannot read a script exits 2, with which a hook refuses the
// call or the prompt it runs before. Without the script, as while a runtime is
// replaced, the sourced hooks therefore do nothing.
func TestSourcedNoticesRefuseNothingWithoutTheScript(t *testing.T) {
	bp := Paths{ProjectDir: filepath.Join(t.TempDir(), "Imprint's install"), VenvPython: "unused", DataDir: "/data"}
	shells := [][]string{{"sh", "-c"}, {"bash", "-c"}, {"dash", "-c"}}
	if runtime.GOOS == "windows" {
		shells = [][]string{{filepath.Join(os.Getenv("ProgramFiles"), "Git", "bin", "bash.exe"), "-c"}}
	}
	ran := 0
	for _, shell := range shells {
		if _, err := exec.LookPath(shell[0]); err != nil {
			continue
		}
		ran++
		for _, command := range []string{PromptNoticesCommand(bp), ToolNoticesCommand(bp, "PreToolUse"), ToolNoticesCommand(bp, "PostToolUse")} {
			child := exec.Command(shell[0], append(shell[1:], command)...)
			child.Stdin = strings.NewReader(`{"conversation_id":"conversation-1","tool_name":"MCP:other"}`)
			if output, err := child.CombinedOutput(); err != nil || len(output) != 0 {
				t.Fatalf("%s: %q %v", shell[0], output, err)
			}
		}
	}
	if ran == 0 {
		t.Skip("a shell is needed")
	}
}

func TestOnlyACodexThatKnowsServerCallsTakesThem(t *testing.T) {
	for said, want := range map[string]bool{
		"codex-cli 0.147.0": false, "codex-cli 0.148.0-alpha.3": false, "codex-cli 0.99.4": false, "": false, "codex: not found": false,
		"codex-cli 0.148.0": true, "codex-cli 0.148.1": true, "codex-cli 0.172.0": true, "codex-cli 0.173.0-alpha.2": true, "codex-cli 1.0.0": true,
		"WARNING: proceeding\ncodex-cli 0.172.0": true,
	} {
		if got := CodexTakesServerCalls(said); got != want {
			t.Errorf("%q: %v", said, got)
		}
	}
}

// Codex's notice hooks run the script in sh from the user's login shell, and
// print the notice its server named after the session id Codex puts first in
// the hook's input (ADR 0275). Native Windows uses PowerShell, too slow to
// start after every tool call: a call of the server stands in (ADR 0475).
func TestCodexNoticesCommandPrintsOnce(t *testing.T) {
	bp := Paths{ProjectDir: "/unused", VenvPython: "unused", DataDir: `C:\user's data`}
	if runtime.GOOS == "windows" {
		if got := CodexNoticesCommand(bp, "PostToolUse"); got != "" {
			t.Fatalf("Codex would start PowerShell after every tool call: %s", got)
		}
		return
	}
	shell := ""
	for _, name := range []string{"bash", "sh"} {
		if found, err := exec.LookPath(name); err == nil {
			shell = found
			break
		}
	}
	if shell == "" {
		t.Skip("a shell is needed")
	}
	root := filepath.Join(t.TempDir(), "Imprint's install with spaces")
	if err := os.MkdirAll(filepath.Join(root, "imprint"), 0755); err != nil {
		t.Fatal(err)
	}
	script, err := os.ReadFile(filepath.Join("..", "..", "imprint", "prompt_notices.sh"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "imprint", "prompt_notices.sh"), script, 0644); err != nil {
		t.Fatal(err)
	}
	bp = Paths{ProjectDir: root, VenvPython: "unused", DataDir: filepath.Join(root, "user's data")}
	notices := filepath.Join(bp.DataDir, "prompt-notices")
	if err := os.MkdirAll(notices, 0755); err != nil {
		t.Fatal(err)
	}
	session := "019dd1b2-6a4e-7c12-9f3e-0123456789ab"
	for _, event := range []string{"PostToolUse", "UserPromptSubmit"} {
		command := CodexNoticesCommand(bp, event)
		if !strings.HasPrefix(command, "sh ") || !strings.HasSuffix(command, " "+event) {
			t.Fatalf("command: %s", command)
		}
		if err := os.WriteFile(filepath.Join(notices, session+".notice"), []byte(`"New comment"`), 0644); err != nil {
			t.Fatal(err)
		}
		// Codex's input: session_id first, then the turn and, after a tool, its whole output.
		input := `{"session_id":"` + session + `","turn_id":"turn-1","transcript_path":null,"cwd":"/work",` +
			`"hook_event_name":"` + event + `","model":"m","permission_mode":"default","tool_name":"exec_command",` +
			`"tool_input":{"command":"ls"},"tool_response":"` + strings.Repeat("x", 70000) + `","tool_use_id":"call-1"}`
		run := func() string {
			child := exec.Command(shell, "-c", command)
			child.Stdin = strings.NewReader(input)
			var stdout bytes.Buffer
			child.Stdout = &stdout
			if err := child.Run(); err != nil {
				t.Fatalf("%s: %v", event, err)
			}
			return stdout.String()
		}
		want := `{"hookSpecificOutput":{"hookEventName":"` + event + `","additionalContext":"New comment"}}` + "\n"
		if got := run(); got != want {
			t.Fatalf("%s, first: %q", event, got)
		}
		if again := run(); again != "" {
			t.Fatalf("%s, second: %q", event, again)
		}
		if by, err := os.ReadFile(filepath.Join(notices, session+".notice-by")); err != nil || string(by) != event {
			t.Fatalf("%s left %q (%v) for the server", event, by, err)
		}
	}
}

// Codex runs a hook in the login shell, and in PowerShell on Windows (ADR
// 0475). Its approval hook, from an install whose path has spaces and an
// apostrophe, leaves a request of `codex exec` to Codex at once: nothing
// printed, nothing recorded for the dashboard (ADR 0515).
func TestCodexPermissionRequestCommandLeavesExecModeToCodex(t *testing.T) {
	python := "python3"
	if runtime.GOOS == "windows" {
		python = "python"
	}
	interpreter, err := exec.LookPath(python)
	if err != nil {
		t.Skip("Python needed for hook execution fixture")
	}
	root := installHookFixture(t)
	bp := Paths{ProjectDir: root, VenvPython: interpreter, DataDir: filepath.Join(root, "user's data")}
	rollout := filepath.Join(root, "rollout.jsonl")
	if err := os.WriteFile(rollout, []byte(`{"type":"session_meta","payload":{"originator":"codex_exec","source":"exec"}}`+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	payload, err := json.Marshal(map[string]any{"session_id": "s1", "turn_id": "t1", "transcript_path": rollout, "cwd": root,
		"hook_event_name": "PermissionRequest", "model": "gpt", "permission_mode": "default", "tool_name": "Bash",
		"tool_input": map[string]any{"command": "touch notes.txt", "description": "Allow it?"}})
	if err != nil {
		t.Fatal(err)
	}
	child := copilotShellCommand(CodexPermissionRequestCommand(bp))
	child.Stdin = bytes.NewReader(payload)
	var stderr bytes.Buffer
	child.Stderr = &stderr
	started := time.Now()
	output, err := child.Output()
	if err != nil || len(bytes.TrimSpace(output)) != 0 {
		t.Fatalf("%v: printed %q, said %q", err, output, stderr.String())
	}
	if waited := time.Since(started); waited > 10*time.Second {
		t.Fatalf("held exec mode's request for %s", waited)
	}
	if entries, _ := os.ReadDir(filepath.Join(bp.DataDir, "prompts")); len(entries) != 0 {
		t.Fatalf("recorded %d files", len(entries))
	}
}
