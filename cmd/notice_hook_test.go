package cmd

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// Codex on Windows runs its hooks in cmd.exe, so Istaryo's command does what
// prompt_notices.sh does: it prints what waits for the session, once, and
// leaves a stamp on every run (ADR 0464).
func TestNoticeHookPrintsOnceAndStampsEveryRun(t *testing.T) {
	data := filepath.Join(t.TempDir(), "user's data")
	folder := filepath.Join(data, "prompt-notices")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	session := "019dd1b2-6a4e-7c12-9f3e-0123456789ab"
	read := func(name string) string {
		content, _ := os.ReadFile(filepath.Join(folder, session+name))
		return string(content)
	}
	for _, event := range []string{"PostToolUse", "UserPromptSubmit"} {
		input := `{"session_id":"` + session + `","turn_id":"t","hook_event_name":"` + event + `","tool_input":{"session_id":"another-session"},"tool_response":"` +
			strings.Repeat("x", 70000) + `"}`
		run := func(args ...string) string {
			var out bytes.Buffer
			NoticeHook(args, strings.NewReader(input), &out)
			return out.String()
		}
		if err := os.WriteFile(filepath.Join(folder, session+".notice"), []byte(`"New comment"`), 0o644); err != nil {
			t.Fatal(err)
		}
		if got := run(data, "Stop") + run(data) + run(filepath.Join(data, "missing"), event); got != "" {
			t.Fatalf("a call it should not answer: %q", got)
		}
		if got, want := run(data, event), `{"hookSpecificOutput":{"hookEventName":"`+event+`","additionalContext":"New comment"}}`+"\n"; got != want {
			t.Fatalf("%s, first: %q", event, got)
		}
		if got := run(data, event); got != "" {
			t.Fatalf("%s, second: %q", event, got)
		}
		if read(".notice-by") != event || !strings.HasPrefix(read(".hook"), event+" ") {
			t.Fatalf("%s left %q and %q for the server", event, read(".notice-by"), read(".hook"))
		}
	}
	left, _ := os.ReadDir(folder)
	if len(left) != 2 {
		t.Fatalf("left behind: %v", left)
	}
	var out bytes.Buffer
	NoticeHook([]string{data, "PostToolUse"}, strings.NewReader(`{"session_id":"../../escape-from-here"}`), &out)
	if after, _ := os.ReadDir(folder); len(after) != 2 || out.Len() != 0 {
		t.Fatalf("a session id that names no file: %v %q", after, out.String())
	}
}
