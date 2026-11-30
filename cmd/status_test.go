package cmd

import (
	"os"
	"path/filepath"
	"testing"
)

func writeSettings(t *testing.T, body string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "settings.json")
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

// Imprint's hooks today: hook_entry.py with a Windows or POSIX path, the WSL
// launcher and prompt_notices.sh. Status said DISABLED for all of them while
// it looked only for the hook commands of April 2026.
func TestCountImprintHooksRecognisesTodaysCommands(t *testing.T) {
	settings := writeSettings(t, `{"hooks": {
  "SessionStart": [{"hooks": [{"type": "command", "command": "\"C:\\Imprint\\.venv\\Scripts\\python.exe\" \"C:\\Imprint\\imprint\\hook_entry.py\" session-start \"C:\\Imprint\\data\""}]}],
  "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "'/opt/imprint/.venv/bin/python' '/opt/imprint/imprint/hook_entry.py' pre-read '/opt/imprint/data'"}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "'/home/me/.claude/imprint-wsl' hook stop"}]}],
  "UserPromptSubmit": [{"hooks": [
    {"type": "command", "command": "IMPRINT_PROMPT_DATA=\"/opt/imprint/data\" . \"/opt/imprint/imprint/prompt_notices.sh\""},
    {"type": "command", "command": "notify-send prompt"}]}]
}}`)
	if got := countImprintHooks(settings, "/opt/imprint/data"); got != 4 {
		t.Fatalf("counted %d of Imprint's hooks, want 4", got)
	}
}

func TestCountImprintHooksIgnoresOtherHooks(t *testing.T) {
	settings := writeSettings(t, `{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}]}}`)
	if got := countImprintHooks(settings, "/opt/imprint/data"); got != 0 {
		t.Fatalf("counted %d hooks of another tool as Imprint's", got)
	}
	if got := countImprintHooks(filepath.Join(t.TempDir(), "missing.json"), "/opt/imprint/data"); got != 0 {
		t.Fatalf("counted %d hooks in a missing file", got)
	}
}
